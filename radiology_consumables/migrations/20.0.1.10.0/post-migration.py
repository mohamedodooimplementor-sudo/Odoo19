def migrate(cr, version):
    """Template line condition became three tick boxes (a line applies when ANY ticked
    case applies; none ticked = always). Convert the old single choice, then drop it."""
    cr.execute("""SELECT 1 FROM information_schema.columns
                  WHERE table_name = 'rc_consumption_template_line' AND column_name = 'condition'""")
    if not cr.fetchone():
        return
    cr.execute("""UPDATE rc_consumption_template_line
                     SET on_contrast = ("condition" = 'contrast'),
                         on_allergy = ("condition" = 'allergy'),
                         on_gown = ("condition" = 'gown')""")
    cr.execute('ALTER TABLE rc_consumption_template_line DROP COLUMN "condition"')
