from odoo import Command, _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_is_zero

SCRAP_REASONS = [
    ('defective', 'Defective / Faulty'),
    ('extravasation', 'Extravasation'),
    ('human_error', 'Human Error'),
    ('damaged', 'Damaged'),
    ('expired', 'Expired'),
    ('other', 'Other'),
]
SCRAP_PROTECTED = {'state', 'picking_id', 'confirmed_by', 'confirm_date'}


class RcScrap(models.Model):
    _name = 'rc.scrap'
    _inherit = ['rc.stock.mixin', 'mail.thread']
    _description = 'Room Scrap'
    _order = 'id desc'

    name = fields.Char(default=lambda s: _('New'), readonly=True, copy=False)
    state = fields.Selection([
        ('draft', 'Draft'), ('done', 'Done'), ('cancel', 'Cancelled'),
    ], default='draft', tracking=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    room_id = fields.Many2one(
        'stock.location', string='Room / Lab', required=True, tracking=True,
        domain="[('usage', '=', 'internal'), '|', ('is_room', '=', True), ('is_lab', '=', True)]",
        default=lambda s: s.env['stock.location'].search(
            [('rc_responsible_ids', 'in', s.env.uid)], limit=1))
    loss_location_id = fields.Many2one(
        'stock.location', string='Loss Location', readonly=True, copy=False,
        compute='_compute_loss_location', store=True, precompute=True,
        help='Taken from the Loss / Scrap Location in Consumables Setup.')
    date = fields.Datetime(default=fields.Datetime.now)
    user_id = fields.Many2one('res.users', string='Responsible', default=lambda s: s.env.user)
    exam_id = fields.Many2one('rc.exam.consumption', string='Exam', readonly=True, copy=False, index=True)
    line_ids = fields.One2many('rc.scrap.line', 'scrap_id', string='Products')
    picking_id = fields.Many2one('stock.picking', string='Stock Transfer', readonly=True, copy=False, tracking=True)
    confirmed_by = fields.Many2one('res.users', readonly=True, copy=False)
    confirm_date = fields.Datetime(readonly=True, copy=False)
    notes = fields.Text()

    @api.depends('company_id')
    def _compute_loss_location(self):
        for rec in self:
            rec.loss_location_id = rec.company_id.sudo().rc_loss_location_id

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                bad = {k for k in SCRAP_PROTECTED
                       if vals.get(k) and not (k == 'state' and vals[k] == 'draft')}
                if bad:
                    raise AccessError(_('These fields are managed by the workflow: %s', ', '.join(sorted(bad))))
                if vals.get('exam_id'):
                    raise AccessError(_('The exam link is set by the Scrap button on the exam.'))
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('rc.scrap') or _('New')
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if SCRAP_PROTECTED & set(vals) or 'exam_id' in vals:
                raise AccessError(_('These fields are managed by the workflow and cannot be edited directly.'))
            if any(r.state != 'draft' for r in self) and \
                    {'room_id', 'company_id', 'date', 'line_ids'} & set(vals):
                raise AccessError(_('A confirmed scrap cannot be changed.'))
        return super().write(vals)

    def unlink(self):
        if any(r.state == 'done' for r in self):
            raise UserError(_('A confirmed scrap cannot be deleted.'))
        return super().unlink()

    def _check_room_access(self):
        user = self.env.user
        for rec in self:
            if self._rc_is_storekeeper() or user.has_group('radiology_consumables.group_rc_manager'):
                continue
            if user not in rec.room_id.rc_responsible_ids:
                raise UserError(_('Only the staff of %s can scrap from this room.', rec.room_id.display_name))

    def _check_available(self):
        """Fail before anything is created when the room is short of stock."""
        self.ensure_one()
        Quant = self.env['stock.quant'].sudo()
        needed = {}
        for line in self.line_ids:
            key = (line.product_id, line.lot_id)
            needed[key] = needed.get(key, 0.0) + line.qty
        for (product, lot), qty in needed.items():
            product = product.sudo()
            if 'is_storable' in product._fields and not product.is_storable:
                continue
            avail = Quant._get_available_quantity(
                product, self.room_id.sudo(), lot_id=lot.sudo() if lot else None, strict=False)
            if avail < qty:
                raise UserError(_(
                    'Not enough stock of %(product)s in %(loc)s: available %(avail)s, requested %(qty)s.',
                    product=product.display_name, loc=self.room_id.display_name,
                    avail=avail, qty=qty))

    def action_confirm(self):
        """Create ONE validated internal transfer: Room -> Loss location."""
        self.env.cr.execute('SELECT id FROM rc_scrap WHERE id IN %s FOR UPDATE', (tuple(self.ids or [0]),))
        for rec in self:
            if rec.state != 'draft':
                continue
            rec._check_room_access()
            lines = rec.line_ids.filtered(lambda l: l.qty > 0)
            if not lines:
                raise UserError(_('Add at least one product with a quantity.'))
            if any(l.qty < 0 for l in rec.line_ids):
                raise UserError(_('Quantities cannot be negative.'))
            rec.company_id._rc_ensure_locations()
            loss = rec.company_id.sudo().rc_loss_location_id
            if not loss:
                raise UserError(_('Please configure the Loss / Scrap Location in Consumables Setup.'))
            rec._check_available()

            entries = [(l.product_id, l.qty, l.lot_id) for l in lines]
            picking, moves = rec._rc_picking(entries, rec.room_id, loss, origin=rec.name)
            if picking:
                result = picking.with_context(
                    skip_immediate=True, skip_backorder=True,
                    picking_ids_not_to_backorder=picking.ids,
                ).button_validate()
                if isinstance(result, dict) or picking.state != 'done':
                    raise UserError(_(
                        'The scrap transfer %s could not be validated. Check the stock in the room.',
                        picking.display_name))
            for line, move in zip(lines, moves):
                if move:
                    line.sudo().move_id = move
            rec.sudo().write({
                'state': 'done',
                'loss_location_id': loss.id,
                'picking_id': picking.id if picking else False,
                'confirmed_by': self.env.uid,
                'confirm_date': fields.Datetime.now(),
            })
        return True

    def action_cancel(self):
        self._check_room_access()
        self.filtered(lambda r: r.state == 'draft').sudo().write({'state': 'cancel'})

    picking_count = fields.Integer(compute='_compute_picking_count')

    @api.depends('picking_id')
    def _compute_picking_count(self):
        for rec in self:
            rec.picking_count = 1 if rec.picking_id else 0

    def action_open_picking(self):
        self.ensure_one()
        if not self.picking_id:
            raise UserError(_('There is no stock transfer linked to this scrap.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Stock Transfer'),
            'res_model': 'stock.picking',
            'res_id': self.picking_id.id,
            'view_mode': 'form',
            'target': 'current',
        }


class RcScrapLine(models.Model):
    _name = 'rc.scrap.line'
    _description = 'Room Scrap Line'

    scrap_id = fields.Many2one('rc.scrap', required=True, ondelete='cascade', index=True)
    product_id = fields.Many2one('product.product', required=True, domain="[('type', '=', 'consu')]")
    uom_id = fields.Many2one(related='product_id.uom_id')
    tracking = fields.Selection(related='product_id.tracking')
    lot_id = fields.Many2one('stock.lot', domain="[('product_id', '=', product_id)]")
    qty = fields.Float(string='Quantity', default=1.0, digits='Product Unit')
    reason = fields.Selection(SCRAP_REASONS, default='defective', required=True)
    notes = fields.Char()
    exam_line_id = fields.Many2one('rc.exam.consumption.line', string='Exam Line', readonly=True,
                                   copy=False, ondelete='set null')
    move_id = fields.Many2one('stock.move', readonly=True, copy=False)
    picking_id = fields.Many2one('stock.picking', related='move_id.picking_id', store=True, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            if any(v.get('move_id') or v.get('exam_line_id') for v in vals_list):
                raise AccessError(_('The stock move of a line is set by the workflow.'))
            scraps = self.env['rc.scrap'].browse([v['scrap_id'] for v in vals_list if v.get('scrap_id')])
            if any(s.state != 'draft' for s in scraps):
                raise AccessError(_('Products can only be added while the scrap is a draft.'))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if {'move_id', 'exam_line_id'} & set(vals):
                raise AccessError(_('The stock move of a line is set by the workflow.'))
            if any(l.scrap_id.state != 'draft' for l in self):
                raise AccessError(_('A confirmed scrap cannot be changed.'))
        return super().write(vals)

    def unlink(self):
        if not self.env.su and any(l.scrap_id.state != 'draft' for l in self):
            raise AccessError(_('A confirmed scrap cannot be changed.'))
        return super().unlink()


class RcExamConsumptionScrap(models.Model):
    _inherit = 'rc.exam.consumption'

    scrap_ids = fields.One2many('rc.scrap', 'exam_id', string='Scraps')
    scrap_count = fields.Integer(compute='_compute_scrap_count')

    @api.depends('scrap_ids')
    def _compute_scrap_count(self):
        for rec in self:
            rec.scrap_count = len(rec.scrap_ids)

    def action_view_scraps(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Scrap'),
            'res_model': 'rc.scrap',
            'view_mode': 'list,form',
            'domain': [('exam_id', '=', self.id)],
            'target': 'current',
        }

    def action_open_scrap_wizard(self):
        self.ensure_one()
        if self.state == 'cancel':
            raise UserError(_('You cannot scrap on a cancelled exam.'))
        if not self.room_id:
            raise UserError(_('Choose the room before scrapping.'))
        if not self.line_ids.filtered(lambda l: not l.locked):
            raise UserError(_('This exam has no products in an open stage to scrap.'))
        wizard = self.env['rc.exam.scrap.wizard'].create({'exam_id': self.id})
        return {
            'type': 'ir.actions.act_window',
            'name': _('Scrap'),
            'res_model': 'rc.exam.scrap.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }


class RcExamScrapWizard(models.TransientModel):
    _name = 'rc.exam.scrap.wizard'
    _description = 'Scrap Exam Products'

    exam_id = fields.Many2one('rc.exam.consumption', required=True, readonly=True)
    room_id = fields.Many2one(related='exam_id.room_id', string='Room / Lab')
    company_id = fields.Many2one(related='exam_id.company_id')
    loss_location_id = fields.Many2one(
        'stock.location', string='Loss Location', compute='_compute_loss_location')
    line_ids = fields.One2many('rc.exam.scrap.wizard.line', 'wizard_id', string='Products')
    available_line_ids = fields.Many2many(
        'rc.exam.consumption.line', compute='_compute_available_lines',
        help='Exam products whose stage is still open. Confirmed stages are hidden.')

    available_product_ids = fields.Many2many(
        'product.product', compute='_compute_available_lines',
        help='Products of the exam lines whose stage is still open.')

    @api.depends('exam_id', 'exam_id.state', 'exam_id.line_ids')
    def _compute_available_lines(self):
        for rec in self:
            lines = rec.exam_id.line_ids.filtered(lambda l: not l.locked)
            rec.available_line_ids = lines
            rec.available_product_ids = lines.product_id

    @api.depends('company_id')
    def _compute_loss_location(self):
        for rec in self:
            rec.loss_location_id = rec.company_id.sudo().rc_loss_location_id

    @api.model
    def _rc_allocate(self, candidates, qty, lot, capacity, reduce_exam_qty):
        """Split `qty` of one product over the exam lines that carry it.

        Lines with the same lot come first. When the exam quantity is reduced, each line
        gives at most what it still has (`capacity` tracks this across wizard rows);
        asking for more than the exam holds is an error. When a replacement is used the
        exam quantity does not change, so the whole quantity goes to the first line.
        Returns [(exam_line, qty)].
        """
        ordered = candidates.sorted(
            key=lambda l: (0 if (lot and l.lot_id == lot) else 1, l.id))
        if not reduce_exam_qty:
            return [(ordered[0], qty)]
        rounding = ordered[0].uom_id.rounding or 0.0001
        remaining = qty
        result = []
        for line in ordered:
            free = capacity.get(line, line.qty_done)
            take = min(free, remaining)
            if take > 0 and not float_is_zero(take, precision_rounding=rounding):
                result.append((line, take))
                capacity[line] = free - take
                remaining -= take
            if float_is_zero(remaining, precision_rounding=rounding):
                return result
        total = sum(ordered.mapped('qty_done'))
        raise UserError(_(
            'You cannot scrap more than the exam quantity of %(product)s (%(qty)s).',
            product=ordered[0].product_id.display_name, qty=total))

    def _rc_do_scrap(self, reduce_exam_qty):
        self.ensure_one()
        exam = self.exam_id
        lines = self.line_ids.filtered(lambda l: l.qty > 0)
        if not lines:
            raise UserError(_('Add at least one product with a quantity.'))
        # Validate and split everything first so nothing is half-done.
        open_lines = exam.line_ids.filtered(lambda l: not l.locked)
        capacity = {}
        allocations = []
        used = {}
        for l in lines:
            candidates = open_lines.filtered(lambda x: x.product_id == l.product_id)
            if not candidates:
                if exam.line_ids.filtered(lambda x: x.product_id == l.product_id):
                    raise UserError(_(
                        '%s belongs to a stage that is already confirmed, so it cannot be scrapped here.',
                        l.product_id.display_name))
                raise UserError(_('Choose products of this exam only.'))
            for exam_line, qty in self._rc_allocate(
                    candidates, l.qty, l.lot_id, capacity, reduce_exam_qty):
                allocations.append((l, exam_line, qty))
                used[exam_line] = used.get(exam_line, 0.0) + qty

        scrap = self.env['rc.scrap'].sudo().with_context(mail_create_nosubscribe=True).create({
            'company_id': exam.company_id.id,
            'room_id': exam.room_id.id,
            'user_id': self.env.uid,
            'exam_id': exam.id,
            'line_ids': [Command.create({
                'product_id': l.product_id.id,
                'lot_id': l.lot_id.id,
                'qty': qty,
                'reason': l.reason,
                'notes': l.notes,
                'exam_line_id': exam_line.id,
            }) for l, exam_line, qty in allocations],
        })
        scrap.with_user(self.env.user).action_confirm()
        if reduce_exam_qty:
            for exam_line, qty in used.items():
                exam_line.sudo().write({'qty_done': exam_line.qty_done - qty})
        exam.message_post(body=_(
            'Scrap %(scrap)s confirmed%(mode)s.',
            scrap=scrap.name,
            mode=_(' (exam quantity reduced)') if reduce_exam_qty else _(' (replaced, exam quantity unchanged)')))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Scrap'),
            'res_model': 'rc.scrap',
            'res_id': scrap.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_confirm(self):
        """Scrap and reduce the product quantity on the exam."""
        return self._rc_do_scrap(reduce_exam_qty=True)

    def action_confirm_replace(self):
        """Scrap and keep the exam quantity (a replacement was used)."""
        return self._rc_do_scrap(reduce_exam_qty=False)


class RcExamScrapWizardLine(models.TransientModel):
    _name = 'rc.exam.scrap.wizard.line'
    _description = 'Scrap Exam Products Line'

    wizard_id = fields.Many2one('rc.exam.scrap.wizard', required=True, ondelete='cascade')
    exam_id = fields.Many2one(related='wizard_id.exam_id')
    available_product_ids = fields.Many2many(related='wizard_id.available_product_ids')
    product_id = fields.Many2one(
        'product.product', string='Product', required=True,
        domain="[('id', 'in', available_product_ids)]")
    uom_id = fields.Many2one(related='product_id.uom_id')
    tracking = fields.Selection(related='product_id.tracking')
    lot_id = fields.Many2one('stock.lot', domain="[('product_id', '=', product_id)]")
    qty_exam = fields.Float(
        string='In Exam', compute='_compute_qty_exam', digits='Product Unit',
        help='Quantity of this product still on the exam, in stages that are open.')
    qty = fields.Float(string='Scrap Qty', default=1.0, digits='Product Unit')
    reason = fields.Selection(SCRAP_REASONS, default='defective', required=True)
    notes = fields.Char()

    @api.depends('product_id', 'wizard_id.available_line_ids')
    def _compute_qty_exam(self):
        for rec in self:
            lines = rec.wizard_id.available_line_ids.filtered(
                lambda l: l.product_id == rec.product_id)
            rec.qty_exam = sum(lines.mapped('qty_done')) if rec.product_id else 0.0

    @api.onchange('product_id')
    def _onchange_product_id(self):
        lines = self.wizard_id.available_line_ids.filtered(
            lambda l: l.product_id == self.product_id)
        lots = lines.lot_id
        self.lot_id = lots if len(lots) == 1 else False

    @api.onchange('product_id', 'qty')
    def _onchange_qty_warning(self):
        if self.product_id and self.qty > self.qty_exam:
            return {'warning': {
                'title': _('Quantity above the exam'),
                'message': _(
                    'Scrap quantity (%(qty)s) is higher than the quantity on the exam (%(exam)s). '
                    '"Confirm" will refuse it; use "Confirm & Replace" to keep the exam quantity unchanged.',
                    qty=self.qty, exam=self.qty_exam),
            }}
