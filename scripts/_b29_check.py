import glob, html.parser, xml.dom.minidom

CANON = "EUR 1,200 pilot · EUR 2,500 workflow in production · EUR 4,000 small app or site"

for f in glob.glob('**/*.html', recursive=True):
    html.parser.HTMLParser().feed(open(f, errors='strict').read())
xml.dom.minidom.parse('sitemap.xml')
print('parse ok')

for p in ('index.html', 'book/index.html', 'brochure/index.html'):
    s = open(p, encoding='utf-8').read()
    print(p, 'canonical:', CANON in s,
          '| AI agent:', 'AI agent' in s,
          '| production agent:', 'production agent' in s,
          '| KWD:', 'KWD' in s)

print('book id=offer:', 'id="offer"' in open('book/index.html', encoding='utf-8').read())
for p in ('index.html', 'work/index.html'):
    print(p, 'links /brochure/:', 'href="/brochure/"' in open(p, encoding='utf-8').read())
