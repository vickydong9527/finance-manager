"""Dependency-free XLSX writer for bookkeeping exports (inline strings, never formulas)."""
import io
import zipfile
import xml.etree.ElementTree as ET
import re
from xml.sax.saxutils import escape as _esc

NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'

def xlsx(sheets):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>' + ''.join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1,len(sheets)+1)) + '</Types>')
        z.writestr('_rels/.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr('xl/workbook.xml', f'<workbook xmlns="{NS}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>' + ''.join(f'<sheet name="{_esc(re.sub(r"[][:*?/\\\\]", " ", name))[:31]}" sheetId="{i}" r:id="rId{i}"/>' for i,(name,_) in enumerate(sheets,1)) + '</sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + ''.join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1,len(sheets)+1)) + '</Relationships>')
        for i,(_,records) in enumerate(sheets,1):
            root=ET.Element('worksheet', xmlns=NS)
            sd=ET.SubElement(root,'sheetData')
            for rn, record in enumerate(records,1):
                row=ET.SubElement(sd,'row',r=str(rn))
                for cn,v in enumerate(record):
                    col=''; n=cn+1
                    while n: n,m=divmod(n-1,26); col=chr(65+m)+col
                    cell=ET.SubElement(row,'c',r=f'{col}{rn}')
                    if isinstance(v,(int,float)): ET.SubElement(cell,'v').text=str(v)
                    else:
                        cell.set('t','inlineStr'); t=ET.SubElement(ET.SubElement(cell,'is'),'t',{'xml:space':'preserve'}); t.text=re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(v or ''))[:32767]
            z.writestr(f'xl/worksheets/sheet{i}.xml',ET.tostring(root,encoding='utf-8',xml_declaration=True))
    return buf.getvalue()
