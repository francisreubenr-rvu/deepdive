"""Native PowerPoint bar charts backed by a real XLSX. Stdlib only; never follows links."""

import io, math, re
from html import escape
from zipfile import ZipFile, ZIP_DEFLATED

P = 'http://schemas.openxmlformats.org/package/2006/relationships'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
S = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
C = 'http://schemas.openxmlformats.org/drawingml/2006/chart'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
T = 'http://schemas.openxmlformats.org/package/2006/content-types'
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def x(v):
    return escape(re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', '', str(v)), quote=True)


def col(i):
    o = ''
    while i:
        i, rem = divmod(i - 1, 26)
        o = chr(65 + rem) + o
    return o


def number(v):
    if type(v) not in (int, float) or not math.isfinite(v):
        raise ValueError('Only finite measured chart numbers may be embedded.')
    return str(v)


def rels(rows):
    return (
        XML
        + f'<Relationships xmlns="{P}">'
        + ''.join(f'<Relationship Id="{i}" Type="{R}/{typ}" Target="{target}"/>' for i, typ, target in rows)
        + '</Relationships>'
    )


def workbook(headers, rows):
    out = io.BytesIO()
    with ZipFile(out, 'w', ZIP_DEFLATED) as z:
        z.writestr(
            '[Content_Types].xml',
            XML
            + f'<Types xmlns="{T}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        )
        z.writestr('_rels/.rels', rels([('rId1', 'officeDocument', 'xl/workbook.xml')]))
        z.writestr(
            'xl/workbook.xml',
            XML
            + f'<workbook xmlns="{S}" xmlns:r="{R}"><sheets><sheet name="ChartData" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        z.writestr('xl/_rels/workbook.xml.rels', rels([('rId1', 'worksheet', 'worksheets/sheet1.xml')]))
        rr = []
        for i, row in enumerate([headers, *rows], 1):
            if len(row) != len(headers):
                raise ValueError('Chart data rows do not have consistent columns.')
            cells = []
            for j, v in enumerate(row, 1):
                # Text is always a literal inline string (never a formula or external relationship).
                cell = f'{col(j)}{i}'
                cells.append(
                    f'<c r="{cell}"><v>{number(v)}</v></c>'
                    if type(v) in (int, float)
                    else f'<c r="{cell}" t="inlineStr"><is><t>{x(v)}</t></is></c>'
                )
            rr.append(f'<row r="{i}">' + ''.join(cells) + '</row>')
        z.writestr(
            'xl/worksheets/sheet1.xml',
            XML
            + f'<worksheet xmlns="{S}"><dimension ref="A1:{col(len(headers))}{len(rows) + 1}"/><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><sheetFormatPr defaultRowHeight="15"/><cols><col min="1" max="1" width="32" customWidth="1"/><col min="2" max="{len(headers)}" width="22" customWidth="1"/></cols><sheetData>'
            + ''.join(rr)
            + '</sheetData></worksheet>',
        )
    return out.getvalue()


def chart_part(headers, rows, series_columns, *, ceiling=None):
    if not rows or not series_columns:
        raise ValueError('No chart without data.')
    colors = ['175449', 'B85D3D', '757B50']

    def ref(kind, formula, values):
        tag = 'num' if kind == 'num' else 'str'
        fmt = '<c:formatCode>General</c:formatCode>' if tag == 'num' else ''
        pts = ''.join(
            f'<c:pt idx="{i}"><c:v>{number(v) if tag == "num" else x(v)}</c:v></c:pt>' for i, v in enumerate(values)
        )
        return f'<c:{tag}Ref><c:f>{formula}</c:f><c:{tag}Cache>{fmt}<c:ptCount val="{len(values)}"/>{pts}</c:{tag}Cache></c:{tag}Ref>'

    n = len(rows)
    series = []
    for i, j in enumerate(series_columns):
        letter = col(j + 1)
        color = colors[i % len(colors)]
        title = ref('str', f"ChartData!${letter}$1", [headers[j]])
        categories = ref('str', f'ChartData!$A$2:$A${n + 1}', [r[0] for r in rows])
        vals = ref('num', f'ChartData!${letter}$2:${letter}${n + 1}', [row[j] for row in rows])
        series.append(
            f'<c:ser><c:idx val="{i}"/><c:order val="{i}"/><c:tx>{title}</c:tx><c:spPr><a:solidFill><a:srgbClr val="{color}"/></a:solidFill><a:ln><a:noFill/></a:ln></c:spPr><c:cat>{categories}</c:cat><c:val>{vals}</c:val></c:ser>'
        )
    maxi = f'<c:max val="{number(ceiling)}"/>' if ceiling is not None and ceiling > 0 else ''
    axes = f'<c:catAx><c:axId val="55101"/><c:scaling><c:orientation val="maxMin"/></c:scaling><c:axPos val="l"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="nextTo"/><c:crossAx val="55102"/><c:crosses val="autoZero"/><c:auto val="1"/><c:lblAlgn val="ctr"/><c:lblOffset val="100"/></c:catAx><c:valAx><c:axId val="55102"/><c:scaling><c:orientation val="minMax"/>{maxi}<c:min val="0"/></c:scaling><c:axPos val="b"/><c:majorGridlines/><c:numFmt formatCode="General" sourceLinked="0"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="nextTo"/><c:crossAx val="55101"/><c:crosses val="max"/><c:crossBetween val="between"/></c:valAx>'
    leg = '<c:legend><c:legendPos val="b"/><c:layout/><c:overlay val="0"/></c:legend>' if len(series) > 1 else ''
    return (
        XML
        + f'<c:chartSpace xmlns:c="{C}" xmlns:a="{A}" xmlns:r="{R}"><c:date1904 val="0"/><c:lang val="en-US"/><c:roundedCorners val="0"/><c:chart><c:autoTitleDeleted val="1"/><c:plotArea><c:layout/><c:barChart><c:barDir val="bar"/><c:grouping val="clustered"/><c:varyColors val="0"/>'
        + ''.join(series)
        + f'<c:gapWidth val="68"/><c:axId val="55101"/><c:axId val="55102"/></c:barChart>{axes}</c:plotArea>{leg}<c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/></c:chart><c:spPr><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr><c:externalData r:id="rIdWorkbook"><c:autoUpdate val="0"/></c:externalData></c:chartSpace>'
    )


def frame(shape_id, rid, desc, x0, y, w, h):
    offx, offy, cx, cy = [round(v * 914400) for v in (x0, y, w, h)]
    return f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{shape_id}" name="Editable chart {shape_id}" descr="{x(desc)}"/><p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="{offx}" y="{offy}"/><a:ext cx="{cx}" cy="{cy}"/></p:xfrm><a:graphic><a:graphicData uri="{C}"><c:chart xmlns:c="{C}" r:id="{rid}"/></a:graphicData></a:graphic></p:graphicFrame>'
