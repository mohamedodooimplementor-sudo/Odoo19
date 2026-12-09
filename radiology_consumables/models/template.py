from odoo import _, api, fields, models

PHASES = [
    ('prep', 'Preparation'),
    ('scan', 'Scan Room'),
    ('post', 'After Exam'),
]


class RcConsumptionTemplate(models.Model):
    _name = 'rc.consumption.template'
    _description = 'Exam Consumption Template'
    _order = 'name'

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company)
    service_tmpl_ids = fields.Many2many(
        'product.template', 'rc_template_service_rel', 'template_id', 'tmpl_id',
        string='Exam Services', domain="[('type', '=', 'service')]")
    line_ids = fields.One2many('rc.consumption.template.line', 'template_id', string='Consumables')


class RcConsumptionTemplateLine(models.Model):
    _name = 'rc.consumption.template.line'
    _description = 'Exam Consumption Template Line'
    _order = 'sequence, id'

    template_id = fields.Many2one('rc.consumption.template', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    phase = fields.Selection(PHASES, required=True, default='prep')
    product_id = fields.Many2one('product.product', required=True, domain="[('type', '=', 'consu')]")
    qty = fields.Float(string='Quantity', default=1.0)
    uom_id = fields.Many2one(related='product_id.uom_id')
    # Case conditions: a line with none ticked is added to every exam ("Always").
    # A line with one or more ticked is added when ANY of them applies to the exam.
    on_contrast = fields.Boolean(string='With Contrast')
    on_allergy = fields.Boolean(string='Allergy Case')
    on_gown = fields.Boolean(string='Gown Needed')
    condition_label = fields.Char(compute='_compute_condition_label')

    @api.depends('on_contrast', 'on_allergy', 'on_gown')
    def _compute_condition_label(self):
        for rec in self:
            names = []
            if rec.on_contrast:
                names.append(_('With Contrast'))
            if rec.on_allergy:
                names.append(_('Allergy Case'))
            if rec.on_gown:
                names.append(_('Gown Needed'))
            rec.condition_label = ', '.join(names) if names else _('Always')

    def _rc_applies(self, exam):
        """True when this template line must be on `exam`."""
        self.ensure_one()
        if not (self.on_contrast or self.on_allergy or self.on_gown):
            return True
        return bool(
            (self.on_contrast and exam.with_contrast)
            or (self.on_allergy and exam.allergy_case)
            or (self.on_gown and exam.needs_gown))
