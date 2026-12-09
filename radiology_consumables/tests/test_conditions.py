from odoo.tests import tagged

from .common import RcCommon


@tagged('post_install', '-at_install')
class TestConditions(RcCommon):

    def test_always_only_when_nothing_ticked(self):
        exam = self._exam()
        self.assertEqual(self._products(exam), self.syringe)

    def test_contrast_adds_its_items(self):
        exam = self._exam(with_contrast=True)
        self.assertEqual(
            self._products(exam), self.syringe + self.cannula + self.shared_item)

    def test_any_of_several_conditions_is_enough(self):
        """The kit is marked for contrast OR allergy: allergy alone adds it."""
        exam = self._exam(allergy_case=True)
        self.assertEqual(
            self._products(exam), self.syringe + self.antihistamine + self.shared_item)

    def test_gown(self):
        exam = self._exam(needs_gown=True)
        self.assertEqual(self._products(exam), self.syringe + self.gown)

    def test_condition_label(self):
        labels = {l.product_id: l.condition_label for l in self.template.line_ids}
        self.assertIn('Contrast', labels[self.shared_item])
        self.assertIn('Allergy', labels[self.shared_item])
        self.assertEqual(labels[self.syringe], 'Always')

    def test_ticking_later_adds_items_and_keeps_manual_and_edits(self):
        exam = self._exam()
        syringe_line = exam.line_ids.filtered(lambda l: l.product_id == self.syringe)
        syringe_line.qty_done = 5
        self.Line.create({
            'consumption_id': exam.id, 'product_id': self.manual_item.id,
            'phase': 'prep', 'qty_done': 2})

        exam.with_contrast = True
        exam._rc_fill_lines()
        self.assertIn(self.cannula, self._products(exam))
        self.assertIn(self.manual_item, self._products(exam))
        self.assertEqual(syringe_line.qty_done, 5, 'edited quantity must survive a reload')

        exam.with_contrast = False
        exam._rc_fill_lines()
        self.assertNotIn(self.cannula, self._products(exam))
        self.assertNotIn(self.shared_item, self._products(exam))
        self.assertIn(self.manual_item, self._products(exam))
        self.assertEqual(syringe_line.qty_done, 5)

    def test_reload_twice_does_not_duplicate(self):
        exam = self._exam(with_contrast=True)
        count = len(exam.line_ids)
        exam._rc_fill_lines()
        exam._rc_fill_lines()
        self.assertEqual(len(exam.line_ids), count)

    def test_legacy_line_is_adopted_not_duplicated(self):
        """A line made before template links existed is reused for the same item."""
        exam = self.Exam.create({'room_id': self.room.id, 'template_id': self.template.id})
        legacy = self.Line.create({
            'consumption_id': exam.id, 'product_id': self.syringe.id, 'phase': 'prep'})
        exam._rc_fill_lines()
        syringes = exam.line_ids.filtered(lambda l: l.product_id == self.syringe)
        self.assertEqual(syringes, legacy)
        self.assertTrue(legacy.template_line_id)

    def test_hint_lists_unticked_conditions(self):
        exam = self._exam()
        self.assertEqual(len(exam._rc_missing_conditions()), 3)
        self.assertTrue(exam.condition_hint)
        exam.write({'with_contrast': True, 'allergy_case': True, 'needs_gown': True})
        self.assertFalse(exam._rc_missing_conditions())
        self.assertFalse(exam.condition_hint)

    def test_confirm_check_opens_wizard_when_conditions_missing(self):
        exam = self._exam()
        action = exam.action_confirm_prep_check()
        self.assertEqual(action['res_model'], 'rc.exam.condition.wizard')
        self.assertEqual(exam.state, 'draft')

    def test_condition_wizard_applies_ticks(self):
        exam = self._exam()
        wizard = self.env['rc.exam.condition.wizard'].create({'exam_id': exam.id})
        self.assertTrue(wizard.show_contrast and wizard.show_allergy and wizard.show_gown)
        wizard.with_contrast = True
        wizard._rc_apply()
        self.assertTrue(exam.with_contrast)
        self.assertIn(self.cannula, self._products(exam))
        self.assertEqual(exam.state, 'draft')
