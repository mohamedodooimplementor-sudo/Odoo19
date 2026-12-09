from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import RcCommon


@tagged('post_install', '-at_install')
class TestWizardAccess(RcCommon):

    def test_nurse_opens_scrap_wizard(self):
        exam = self._exam()
        action = exam.with_user(self.nurse).action_open_scrap_wizard()
        wizard = self.env['rc.exam.scrap.wizard'].browse(action['res_id'])
        self.assertEqual(wizard.create_uid, self.nurse)
        self.assertTrue(wizard.with_user(self.nurse).read(['exam_id']))

    def test_other_users_cannot_read_someone_elses_wizard(self):
        exam = self._exam()
        action = exam.with_user(self.nurse).action_open_scrap_wizard()
        wizard = self.env['rc.exam.scrap.wizard'].browse(action['res_id'])
        with self.assertRaises(AccessError):
            wizard.with_user(self.other_nurse).read(['exam_id'])

    def test_nurse_condition_wizard(self):
        exam = self._exam()
        action = exam.with_user(self.nurse).action_confirm_prep_check()
        wizard = self.env['rc.exam.condition.wizard'].browse(action['res_id'])
        self.assertEqual(wizard.create_uid, self.nurse)
        wizard = wizard.with_user(self.nurse)
        wizard.with_contrast = True
        wizard._rc_apply()
        self.assertIn(self.cannula, exam.line_ids.product_id)
        with self.assertRaises(AccessError):
            wizard.with_user(self.other_nurse).read(['exam_id'])
