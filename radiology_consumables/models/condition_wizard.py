from odoo import _, api, fields, models


class RcExamConditionWizard(models.TransientModel):
    _name = 'rc.exam.condition.wizard'
    _description = 'Exam Case Conditions'

    exam_id = fields.Many2one('rc.exam.consumption', required=True, readonly=True)
    with_contrast = fields.Boolean()
    allergy_case = fields.Boolean()
    needs_gown = fields.Boolean()
    show_contrast = fields.Boolean(compute='_compute_show')
    show_allergy = fields.Boolean(compute='_compute_show')
    show_gown = fields.Boolean(compute='_compute_show')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('exam_id'):
                exam = self.env['rc.exam.consumption'].browse(vals['exam_id'])
                for fname in ('with_contrast', 'allergy_case', 'needs_gown'):
                    vals.setdefault(fname, exam[fname])
        return super().create(vals_list)

    @api.depends('exam_id.template_id.line_ids.on_contrast',
                 'exam_id.template_id.line_ids.on_allergy',
                 'exam_id.template_id.line_ids.on_gown')
    def _compute_show(self):
        for rec in self:
            lines = rec.exam_id.template_id.line_ids
            rec.show_contrast = any(lines.mapped('on_contrast'))
            rec.show_allergy = any(lines.mapped('on_allergy'))
            rec.show_gown = any(lines.mapped('on_gown'))

    def _rc_apply(self):
        """Store the ticks on the exam and add the items they call for."""
        self.ensure_one()
        exam = self.exam_id
        exam.write({
            'with_contrast': self.with_contrast,
            'allergy_case': self.allergy_case,
            'needs_gown': self.needs_gown,
        })
        exam._rc_fill_lines()
        return exam

    def action_apply(self):
        """Save the ticks and go on without confirming yet."""
        self._rc_apply()
        return {'type': 'ir.actions.act_window_close'}

    def action_confirm(self):
        """Save the ticks (or none), then confirm the preparation stage."""
        exam = self._rc_apply()
        exam.action_confirm_prep()
        return {'type': 'ir.actions.act_window_close'}
