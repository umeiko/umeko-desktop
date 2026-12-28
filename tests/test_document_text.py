from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from app.document_text import OFFICE_REL, PACKAGE_REL, SHEET, WORD, read_text


class DocumentTextTests(TestCase):
    def extract(self, ext, parts):
        with TemporaryDirectory() as directory:
            file = Path(directory, 'input.' + ext)
            with ZipFile(file, 'w') as book:
                for name, content in parts.items():
                    book.writestr(name, content)
            return read_text(file)

    def test_docx_text_across_runs(self):
        part = f'''<document xmlns="{WORD[1:-1]}"><body>
            <p><r><t>负责人</t></r><r><tab/><t>苏琦</t></r></p>
            <p><r><t>预算</t><br/><t>7500</t></r></p></body></document>'''
        result = self.extract('docx', {'word/document.xml': part})
        self.assertEqual(result, {'text': '负责人\t苏琦\n预算\n7500'})

    def test_reject_doctype_and_unknown_office_packages(self):
        for part in ('<!DOCTYPE x><x/>', 'not xml'):
            self.assertIn('error', self.extract('docx', {'word/document.xml': part}))
        self.assertIn('error', self.extract('xlsx', {'test': 'unknown'}))

    def test_xlsx_sparse_cells_rich_strings_and_cached_values(self):
        result = self.extract('xlsx', {
            'xl/sharedStrings.xml': f'<sst xmlns="{SHEET}"><si><r><t>设</t></r><r><t>备</t></r></si></sst>',
            'xl/workbook.xml': f'''<workbook xmlns="{SHEET}" xmlns:r="{OFFICE_REL}"><sheets>
                <sheet name="明细" r:id="a"/><sheet name="外部" r:id="b"/></sheets></workbook>''',
            'xl/_rels/workbook.xml.rels': f'''<Relationships xmlns="{PACKAGE_REL}">
                <Relationship Id="a" Type="{OFFICE_REL}/worksheet" Target="/xl/worksheets/s.xml"/>
                <Relationship Id="b" Type="{OFFICE_REL}/worksheet" TargetMode="External"
                              Target="https://example.invalid/never-fetch.xml"/></Relationships>''',
            'xl/worksheets/s.xml': f'''<worksheet xmlns="{SHEET}"><sheetData>
                <row><c r="A1" t="s"><v>0</v></c><c r="D1"><f>1+2</f><v>3</v></c></row>
                <row><c r="B3" t="inlineStr"><is><t>运输</t></is></c></row>
                </sheetData></worksheet>''',
        })
        self.assertEqual(result, {'text': '[Sheet: 明细]\nA1=设备\tD1=3\nB3=运输'})
