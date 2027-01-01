"""Check the redacted local delivery and package only linked evidence."""
import csv,hashlib,re,sys,zipfile
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from measure import dest,data,series,reason

class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.files=set()
    def handle_starttag(self,tag,attrs):
        assert tag not in {'script','iframe','object','form','embed','base'}
        for key,value in attrs:
            if key in {'href','src','poster'}:
                assert re.fullmatch(r'[A-Za-z0-9_-]+\.(png|jpg|wav|mp4|csv|md|txt|html)',value)
                self.files.add(value)

def verify(package=False):
    root='Parallel-results.html'
    content=(dest/root).read_text()
    doc=Links()
    doc.feed(content)
    doc.close()
    checklist=(dest/'Acceptance.md').read_text()
    assert list(map(int,re.findall(r'^\| (\d+) \|',checklist,re.M)))==list(range(1,101))
    files=doc.files|{root}
    assert {'Parallel-Nano.mp4','Parallel-Flash.mp4','Parallel-tab-green.mp4',
            'Parallel-tab-pink.mp4','Parallel-trials.csv','Acceptance.md'}<=files
    for name in files:
        f=dest/name
        assert f.is_file() and not f.is_symlink() and f.stat().st_size>0
        if f.suffix in {'.md','.csv','.html'}:
            assert not re.search(r'/Users/|/private/|\.pointdesk/|(?:https?|file)://|\bocto_(tmp|vault|live)_|\bsk-[a-z0-9_-]{12,}',f.read_text(),re.I)
    with (dest/'Parallel-trials.csv').open(newline='')as ledger:
        rows=list(csv.DictReader(ledger))
    assert all(not any(value and value.startswith(('=','+','-','@'))for value in row.values()) for row in rows)
    assert len(set((r['log'],r['preset'],r['index'],r['mode'],r['part'])for r in rows))==len(rows)
    if package:
        d=data()
        expected=[]
        for k in ['quick','setup','sessions','lfm','new','prior','forms','asr','phrasing']:
            expected.extend(d[k])
        for k in ['offline-node','offline-codex','capacity','reopen','bridge']:
            expected.extend(series(k))
        for group in d['controls'].values():expected.extend(group)
        def key(r):
            return (r['log'],r.get('preset',''),str(r.get('index',r.get('id',''))),
                    r.get('mode',''),r.get('part',''),r.get('verdict') or reason(r))
        assert Counter(map(key,rows))==Counter(map(key,expected))
        archive=dest/'Parallel-evidence.zip'
        with zipfile.ZipFile(archive.with_suffix('.tmp'),'w',zipfile.ZIP_DEFLATED,compresslevel=1) as z:
            hashes=[]
            for name in sorted(files):
                payload=(dest/name).read_bytes()
                z.writestr(name,payload)
                hashes.append(hashlib.sha256(payload).hexdigest()+'  '+name)
            z.writestr('SHA256.txt','\n'.join(hashes)+'\n')
        with zipfile.ZipFile(archive.with_suffix('.tmp')) as z:
            assert z.testzip() is None
            assert set(z.namelist())==files|{'SHA256.txt'}
        archive.with_suffix('.tmp').replace(archive)
        print('Packaged',archive.stat().st_size,'bytes')
    print('Checked',len(files),'files and',len(rows),'ledger rows')

if __name__=='__main__':
    assert __debug__
    verify('--pack' in sys.argv)
