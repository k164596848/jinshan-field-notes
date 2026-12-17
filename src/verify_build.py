from pathlib import Path
from lxml import html
from PIL import Image, ImageChops, ImageStat
from urllib.parse import urlsplit, unquote
import re, subprocess, sys, tempfile, filecmp
base=Path(__file__).resolve().parents[1]
site=base/'2026-remake'
tool=Path(__file__).resolve().parent
temporary=tempfile.TemporaryDirectory(prefix='yam-verify-')
built=Path(temporary.name)/'site'
subprocess.run([sys.executable,str(tool/'build_yam.py'),str(base/'2015-original'),str(built)],check=True,stdout=subprocess.DEVNULL)

for folder in (site,built):
 errors=[]
 for page in folder.rglob('*.html'):
  doc=html.fromstring(page.read_text())
  for value in doc.xpath('//@src | //@href'):
   u=urlsplit(value)
   if u.scheme or u.netloc:continue
   target=(page.parent/unquote(u.path)).resolve() if u.path else page
   if not target.exists():errors.append((str(page.relative_to(folder)),value))
   if u.fragment and target.suffix in ('.html','.htm') and target.exists():
    tree=html.fromstring(target.read_text())
    if not tree.xpath('//*[@id=$id or @name=$id]',id=unquote(u.fragment)):errors.append((str(page.relative_to(folder)),value))
 assert not errors,errors
 print(folder.name,': all local links, images and anchors exist')
for page in site.glob('*/*.html'):
 rebuilt=built/page.relative_to(site)
 a=html.fromstring(page.read_text()).xpath('//article')[0]
 b=html.fromstring(rebuilt.read_text()).xpath('//article')[0]
 assert re.sub(rb'>\s+<',b'><',html.tostring(a,with_tail=False))==re.sub(rb'>\s+<',b'><',html.tostring(b,with_tail=False)),str(page)
for filename in ('site.css','site.js'):
 assert (site/'assets'/filename).read_bytes()==(built/'assets'/filename).read_bytes()
home=html.fromstring((site/'index.html').read_text()).xpath('//main')[0]
built_home=html.fromstring((built/'index.html').read_text()).xpath('//main')[0]
def compact(el):return re.sub(r'>\s+<','><',html.tostring(el,encoding='unicode')).strip()
assert compact(home)==compact(built_home),'Home template differs'
print('Home, all 31 article bodies, CSS and JS match a clean rebuild')

def files(root):return {p.relative_to(root) for p in root.rglob('*') if p.is_file() and p.relative_to(root).parts[0]!='original'}
def same_photo(a,b):
 # Trimmed photos are re-encoded by Pillow, and another libjpeg build (CI installs Pillow with pip) may round
 # differently. Rounding moves pixels by an RMS of under 2 levels; a lower quality or another photo moves them more.
 with Image.open(a) as x,Image.open(b) as y:
  return x.size==y.size and max(ImageStat.Stat(ImageChops.difference(x.convert('RGB'),y.convert('RGB'))).rms)<=2
published,rebuilt=files(site),files(built)
assert published==rebuilt,('only published:',sorted(map(str,published-rebuilt)),'only rebuilt:',sorted(map(str,rebuilt-published)))
differs=[f for f in sorted(rebuilt) if (site/f).read_bytes()!=(built/f).read_bytes()]
assert all(f.suffix.lower() in ('.jpg','.jpeg') and same_photo(site/f,built/f) for f in differs),f"Output differs: {list(map(str,differs))}"
print(f'All {len(rebuilt)} published files outside original/ (pages, CSS, JS, artwork, trimmed photos) match the clean build'
      +(f'; {len(differs)} photos re-encoded to the same size and pixels within rounding' if differs else ' byte for byte'))

def same_tree(a,b):
 c=filecmp.dircmp(a,b)
 _,mismatch,errors=filecmp.cmpfiles(a,b,c.common_files,shallow=False)
 assert not (c.left_only or c.right_only or mismatch or errors),(str(a),c.left_only,c.right_only,mismatch,errors)
 for d in c.common_dirs:same_tree(a/d,b/d)
same_tree(site/'original',built/'original')
print('original/ (2015 site copy, return bar and go/ entry pages) matches the clean build')
temporary.cleanup()
