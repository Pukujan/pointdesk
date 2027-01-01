"""Launch an opt-in, uniquely scoped Mac receipt app with a restricted helper."""
import sys, uuid, plistlib, json, shutil, subprocess as sp, time
from pathlib import Path
repo=Path(__file__).resolve().parents[2]
p=repo/'.build/matrix'
source=Path(sys.argv[1]).resolve()/'Contents/Resources'
kind=sys.argv[2] if len(sys.argv)>2 else ''
name={'proof':'Dispatch Studio','mcp':'Delivery Bench','':'Dispatch Lab'}[kind]
root=p/str(uuid.uuid4());root.mkdir(mode=0o700)
bind='org.pointdesk.installer-sample.'+root.name
con=root/(name+'.app/Contents')
(con/'MacOS').mkdir(parents=True)
(root/'receipt.swift').write_text(Path(__file__).with_name('receipt.swift').read_text().replace("Dispatch Lab",name))
sp.run(['xcrun','swiftc','-parse-as-library','-swift-version','5',root/'receipt.swift','-o',root/'launcher'],check=True)
shutil.copy2(root/'launcher',con/'MacOS'/name)
(con/'Info.plist').write_bytes(plistlib.dumps(dict(CFBundleIdentifier=bind,CFBundleExecutable=name,CFBundleName=name,CFBundleDisplayName=name,CFBundlePackageType='APPL',CFBundleVersion='1',NSPrincipalClass='NSApplication',NSHighResolutionCapable=True)))
sp.run(['codesign','-f','-s','-',con.parent],check=True)
r=root/'bin';r.mkdir()
for filename in ('pointdesk.pyz','pointdesk-native'):shutil.copy2(source/filename,r/filename)
shutil.copytree(source/'live',r/'live')
limit=r/'pointdesk-native';limit.rename(r/'restricted-control')
limit.write_text("""#!/usr/bin/python3 -IB
import sys,json,pathlib,subprocess
def run():
 app='"""+bind+"""'
 p=subprocess.Popen([str(pathlib.Path(__file__).with_name('restricted-control')),'--stdio'],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
 for line in sys.stdin:
  req=json.loads(line)
  if req.get('op')!='window_end' and (req.get('op')!='workspace' or (req.get('app')!=app and req.get('action')!='list') or req.get('action') not in {'list','windows','controls','press','set_text','window_frame'}):
   print(json.dumps({'error':'Only named sample controls may be used.'}),flush=True); continue
  p.stdin.write(line.encode());p.stdin.flush()
  data=json.loads(p.stdout.readline())
  if 'apps' in data:data['apps']=[x for x in data['apps'] if x['app']==app]
  print(json.dumps(data),flush=True)
 p.stdin.close()
 p.wait(timeout=2)
run()
""")
limit.chmod(0o755)
(p/(kind+'-target' if kind else 'target')).write_text(str(root))
print('Limited to',bind,flush=True)
sp.run([root/'launcher',root],check=True)
