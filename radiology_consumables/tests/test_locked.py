from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import RcCommon


@tagged('post_install', '-at_install')
class TestLocked(RcCommon):

    def _locked_phases(self, exam):
        return {l.phase for l in exam.line_ids if l.locked}

    def test_nothing_locked_in_draft(self):
        exam = self._exam(with_contrast=True)
        self.assertFalse(self._locked_phases(exam))

    def test_prep_done_locks_prep_only(self):
        exam = self._exam(with_contrast=True)
        exam.sudo().write({'state': 'prep'})
        self.assertEqual(self._locked_phases(exam), {'prep'})

    def test_scan_done_locks_prep_and_scan(self):
        exam = self._exam(with_contrast=True)
        self.Line.create({
            'consumption_id': exam.id, 'product_id': self.manual_item.id, 'phase': 'scan'})
        exam.sudo().write({'state': 'scan'})
        self.assertEqual(self._locked_phases(exam), {'prep', 'scan'})

    def test_done_locks_everything(self):
        exam = self._exam(with_contrast=True)
        exam.sudo().write({'state': 'done'})
        self.assertEqual(self._locked_phases(exam), {'prep', 'post'})

    def test_cannot_add_to_a_locked_stage(self):
        exam = self._exam()
        exam.sudo().write({'state': 'prep'})
        with self.assertRaises(UserError):
            self.Line.create({
                'consumption_id': exam.id, 'product_id': self.manual_item.id, 'phase': 'prep'})
        # an open stage still accepts new items
        self.Line.create({
            'consumption_id': exam.id, 'product_id': self.manual_item.id, 'phase': 'post'})

    def test_reload_leaves_locked_lines_alone(self):
        exam = self._exam()
        exam.sudo().write({'state': 'prep'})
        before = exam.line_ids
        exam._rc_fill_lines()
        self.assertEqual(exam.line_ids, before)
