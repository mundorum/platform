"""Authoring prompts became templates that place the author's material with
{{vignette}}, {{symptoms}}, {{reference}} and {{words}}; nothing is added
around them any more. Saved settings written before, whose explanation or
summary prompt places no field, get the material that used to be put around
them written into the prompt, so they send the same text as before."""
import re

from django.db import migrations

FIELD_RE = re.compile(r'\{\{\s*([^{}]+?)\s*\}\}')
FIELDS = {'vignette', 'symptoms', 'reference', 'words'}
BEFORE = {
    'explanation': '<documents>\n{{reference}}\n</documents>\n\n<vignette>\n{{vignette}}\n</vignette>\n\n'
                   '<symptoms>\n{{symptoms}}\n</symptoms>\n\n',
    'summary': '<documents>\n{{reference}}\n</documents>\n\n',
}
AFTER = {'explanation': '', 'summary': '\n\nLength: at most {{words}} words.'}


def places_a_field(text: str) -> bool:
    return any(m.lower() in FIELDS for m in FIELD_RE.findall(text))


def to_templates(apps, schema_editor):
    AuthoringSettings = apps.get_model('vp', 'AuthoringSettings')
    for row in AuthoringSettings.objects.all():
        data = dict(row.data)
        for part in BEFORE:
            text = data.get(part)
            if isinstance(text, str) and not places_a_field(text):
                data[part] = BEFORE[part] + text + AFTER[part]
        if data != row.data:
            # update(): keep updated_at, which the panel shows as "saved on".
            AuthoringSettings.objects.filter(pk=row.pk).update(data=data)


class Migration(migrations.Migration):

    dependencies = [
        ('vp', '0003_authoring_settings'),
    ]

    operations = [
        migrations.RunPython(to_templates, migrations.RunPython.noop),
    ]
