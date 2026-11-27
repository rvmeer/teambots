"""Tiny helper: one spec -> an uncompressed .drawio file and a PNG of the same name (Pillow).

Coordinates are absolute pixels; edges are polylines (list of points). Run with /tmp/tb-venv/bin/python.
"""
import math
from xml.sax.saxutils import escape
from PIL import Image, ImageDraw, ImageFont

C = {  # fill, stroke
    'person': ('#fff2cc', '#d6b656'), 'ext': ('#fff2cc', '#d6b656'), 'app': ('#d5e8d4', '#82b366'),
    'proxy': ('#dae8fc', '#6c8ebf'), 'sbd': ('#ffe6cc', '#d79b00'), 'azure': ('#e1d5e7', '#9673a6'),
    'store': ('#f5f5f5', '#666666'), 'proj': ('#ffffff', '#b85450'), 'plain': ('#ffffff', '#666666'),
    'grey': ('#f5f5f5', '#999999'), 'red': ('#f8cecc', '#b85450'),
}


def _font(s, bold=False):
    try:
        return ImageFont.load_default(size=s)
    except TypeError:
        return ImageFont.load_default()


class Diagram:
    def __init__(self, w, h, name):
        self.w, self.h, self.name = w, h, name
        self.items = []  # (kind, data)
        self.n = 0

    def _id(self):
        self.n += 1
        return f"c{self.n}"

    def group(self, x, y, w, h, label, kind='proj', fill=None):
        fi, st = C[kind]
        self.items.append(('group', dict(id=self._id(), x=x, y=y, w=w, h=h, label=label, fill=fill or ('#f5f9ff' if kind == 'azgroup' else fi), stroke=st)))

    def zone(self, x, y, w, h, label, fill, stroke):
        self.items.append(('group', dict(id=self._id(), x=x, y=y, w=w, h=h, label=label, fill=fill, stroke=stroke)))

    def box(self, x, y, w, h, label, kind='plain', size=13, dashed=False):
        fi, st = C[kind]
        self.items.append(('box', dict(id=self._id(), x=x, y=y, w=w, h=h, label=label, fill=fi, stroke=st, size=size, dashed=dashed)))
        return (x, y, w, h)

    def note(self, x, y, w, h, text, size=11, color='#555555', align='left'):
        self.items.append(('note', dict(id=self._id(), x=x, y=y, w=w, h=h, label=text, size=size, color=color, align=align)))

    def title(self, text):
        self.note(20, 10, self.w - 40, 30, text, size=17, color='#222222')

    def edge(self, pts, label='', color='#333333', dashed=False, arrow=True, lpos=None, both=False, width=2):
        self.items.append(('edge', dict(id=self._id(), pts=pts, label=label, color=color, dashed=dashed, arrow=arrow, lpos=lpos, both=both, width=width)))

    # -- output -----------------------------------------------------------------------------------------
    def save(self, base):
        self._png(base + '.png')
        self._drawio(base + '.drawio')

    def _png(self, path):
        img = Image.new('RGB', (self.w, self.h), 'white')
        d = ImageDraw.Draw(img)
        for kind, it in self.items:
            if kind == 'group':
                d.rounded_rectangle([it['x'], it['y'], it['x'] + it['w'], it['y'] + it['h']], 8, fill=it['fill'], outline=it['stroke'], width=2)
                d.text((it['x'] + 10, it['y'] + 7), it['label'], fill=it['stroke'], font=_font(14))
            elif kind == 'box':
                x, y, w, h = it['x'], it['y'], it['w'], it['h']
                d.rounded_rectangle([x, y, x + w, y + h], 8, fill=it['fill'], outline=it['stroke'], width=2)
                if it['dashed']:
                    d.rounded_rectangle([x + 3, y + 3, x + w - 3, y + h - 3], 6, outline='white', width=1)
                d.multiline_text((x + w / 2, y + h / 2), it['label'], fill='black', font=_font(it['size']), anchor='mm', align='center', spacing=4)
            elif kind == 'note':
                f = _font(it['size'])
                if it['align'] == 'center':
                    d.multiline_text((it['x'] + it['w'] / 2, it['y'] + it['h'] / 2), it['label'], fill=it['color'], font=f, anchor='mm', align='center', spacing=3)
                else:
                    d.multiline_text((it['x'] + 4, it['y'] + 4), it['label'], fill=it['color'], font=f, spacing=3)
        for kind, it in self.items:
            if kind != 'edge':
                continue
            p, col = it['pts'], it['color']
            for (x1, y1), (x2, y2) in zip(p, p[1:]):
                if it['dashed']:
                    L = math.hypot(x2 - x1, y2 - y1)
                    n = max(1, int(L // 8))
                    for i in range(0, n, 2):
                        a, b = i / n, min(1, (i + 1) / n)
                        d.line([(x1 + (x2 - x1) * a, y1 + (y2 - y1) * a), (x1 + (x2 - x1) * b, y1 + (y2 - y1) * b)], fill=col, width=it['width'])
                else:
                    d.line([(x1, y1), (x2, y2)], fill=col, width=it['width'])

            def head(a_, b_):
                (x1, y1), (x2, y2) = a_, b_
                ang = math.atan2(y2 - y1, x2 - x1)
                d.polygon([(x2, y2), (x2 - 10 * math.cos(ang - .4), y2 - 10 * math.sin(ang - .4)),
                           (x2 - 10 * math.cos(ang + .4), y2 - 10 * math.sin(ang + .4))], fill=col)
            if it['arrow']:
                head(p[-2], p[-1])
            if it['both']:
                head(p[1], p[0])
            if it['label']:
                lp = it['lpos'] or ((p[0][0] + p[-1][0]) / 2, (p[0][1] + p[-1][1]) / 2)
                f = _font(11)
                bb = d.multiline_textbbox(lp, it['label'], font=f, anchor='mm', align='center')
                d.rectangle([bb[0] - 3, bb[1] - 2, bb[2] + 3, bb[3] + 2], fill='white')
                d.multiline_text(lp, it['label'], fill=col if col != '#333333' else '#333333', font=f, anchor='mm', align='center')
        img.save(path)

    def _drawio(self, path):
        cells = []
        for kind, it in self.items:
            lab = escape(it.get('label', ''), {'"': '&quot;'}).replace('\n', '&lt;br&gt;')
            if kind == 'group':
                style = (f"rounded=1;arcSize=2;whiteSpace=wrap;html=1;fillColor={it['fill']};strokeColor={it['stroke']};"
                         f"verticalAlign=top;align=left;spacingLeft=10;fontStyle=1;fontColor={it['stroke']};")
                cells.append(self._v(it, lab, style))
            elif kind == 'box':
                style = (f"rounded=1;whiteSpace=wrap;html=1;fillColor={it['fill']};strokeColor={it['stroke']};"
                         f"fontSize={it['size']};" + ("dashed=1;" if it['dashed'] else ""))
                cells.append(self._v(it, lab, style))
            elif kind == 'note':
                style = (f"text;html=1;whiteSpace=wrap;align={it['align']};verticalAlign={'middle' if it['align']=='center' else 'top'};"
                         f"fontSize={it['size']};fontColor={it['color']};")
                cells.append(self._v(it, lab, style))
        for kind, it in self.items:
            if kind != 'edge':
                continue
            p = it['pts']
            lab = escape(it['label'], {'"': '&quot;'}).replace('\n', '&lt;br&gt;')
            style = (f"edgeStyle=none;html=1;rounded=0;fontSize=11;labelBackgroundColor=#ffffff;strokeColor={it['color']};"
                     f"fontColor={it['color']};strokeWidth={it['width']};endArrow={'block' if it['arrow'] else 'none'};"
                     f"startArrow={'block' if it['both'] else 'none'};" + ("dashed=1;" if it['dashed'] else ""))
            pts = ''.join(f'<mxPoint x="{a}" y="{b}"/>' for a, b in p[1:-1])
            cells.append(f'<mxCell id="{it["id"]}" value="{lab}" style="{style}" edge="1" parent="1">'
                         f'<mxGeometry relative="1" as="geometry"><mxPoint x="{p[0][0]}" y="{p[0][1]}" as="sourcePoint"/>'
                         f'<mxPoint x="{p[-1][0]}" y="{p[-1][1]}" as="targetPoint"/><Array as="points">{pts}</Array></mxGeometry></mxCell>')
        with open(path, 'w') as f:
            f.write(f'<mxfile host="teambots"><diagram name="{escape(self.name, {'"': '&quot;'})}"><mxGraphModel dx="{self.w}" dy="{self.h}" grid="1" '
                    f'gridSize="10" guides="1" page="1" pageWidth="{self.w}" pageHeight="{self.h}" math="0" shadow="0"><root>'
                    f'<mxCell id="0"/><mxCell id="1" parent="0"/>{"".join(cells)}</root></mxGraphModel></diagram></mxfile>\n')

    @staticmethod
    def _v(it, lab, style):
        return (f'<mxCell id="{it["id"]}" value="{lab}" style="{style}" vertex="1" parent="1">'
                f'<mxGeometry x="{it["x"]}" y="{it["y"]}" width="{it["w"]}" height="{it["h"]}" as="geometry"/></mxCell>')


class Seq:
    """Sequence diagram: participants as columns, messages as rows."""

    def __init__(self, name, parts, title, colw=180, top=60, rowh=34, left=30, colors=None):
        self.parts = parts  # list of (key, label, kind)
        self.colw, self.top, self.rowh, self.left = colw, top, rowh, left
        self.x = {k: left + i * colw + colw // 2 for i, (k, _, _) in enumerate(parts)}
        self.rows = []
        self.name, self.title_ = name, title

    def msg(self, a, b, label, color='#333333', dashed=False):
        self.rows.append(('msg', a, b, label, color, dashed))

    def section(self, text):
        self.rows.append(('sec', text))

    def note(self, at, text, width=None):
        self.rows.append(('note', at, text, width))

    def build(self, foot=''):
        w = self.left * 2 + len(self.parts) * self.colw
        h = self.top + 70 + len(self.rows) * self.rowh + 60
        D = Diagram(w, h, self.name)
        D.title(self.title_)
        y0 = self.top
        for k, label, kind in self.parts:
            D.box(self.x[k] - self.colw // 2 + 8, y0, self.colw - 16, 52, label, kind, size=12)
        ybot = h - 40
        for k, *_ in self.parts:
            D.edge([(self.x[k], y0 + 52), (self.x[k], ybot)], color='#aaaaaa', dashed=True, arrow=False, width=1)
        y = y0 + 52 + 30
        for r in self.rows:
            if r[0] == 'msg':
                _, a, b, label, color, dashed = r
                xa, xb = self.x[a], self.x[b]
                if a == b:
                    D.edge([(xa, y - 6), (xa + 40, y - 6), (xa + 40, y + 8), (xa + 4, y + 8)], label, color, dashed,
                           lpos=(xa + 40 + 6 + len(label) * 3, y + 1))
                else:
                    D.edge([(xa, y), (xb, y)], label, color, dashed, lpos=((xa + xb) / 2, y - 9))
            elif r[0] == 'sec':
                D.items.append(('box', dict(id=D._id(), x=10, y=y - 14, w=w - 20, h=24, label=r[1], fill='#eef3fb',
                                            stroke='#c9d6ea', size=12, dashed=False)))
            elif r[0] == 'note':
                _, at, text, width = r
                width = width or self.colw * 2
                D.items.append(('box', dict(id=D._id(), x=self.x[at] - 20, y=y - 13, w=width, h=26, label=text,
                                            fill='#fffbe6', stroke='#d6b656', size=11, dashed=False)))
            y += self.rowh
        if foot:
            D.note(20, h - 30, w - 40, 24, foot, size=11, color='#888888')
        return D
