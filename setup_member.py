"""Prepare the extracted member folder. No scheduled job, paid request or account connection."""
from pathlib import Path
import subprocess as sp,os,sys,shutil,json
root=Path(__file__).resolve().parent
os.umask(0o077)
def run(d,*argv):
    exe=shutil.which(str(argv[0]))
    if not exe:raise SystemExit('Missing '+str(argv[0])+'. See the STR Tool Installer lesson.')
    sp.run([exe,*map(str,argv[1:])],cwd=d,check=True)
def ensure(d):
    py=d/'.venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if not py.is_file():run(d,'uv','venv','--python','3.13','.venv')
    run(d,'uv','pip','install','--python',py,'-r','requirements.lock')
    print('Python for this tool:',py)
    return py
def create(file,text):
    if not file.exists():
        with file.open('x',encoding='utf-8') as f:f.write(text)
        file.chmod(0o600)
    print('Private file:',file)
if (root/'requirements.lock').exists():py=ensure(root)
if (root/'agent.py').exists():
    create(root/'.env',(root/'.env.example').read_text(encoding='utf-8-sig'))
    run(root,py,'agent.py','--help')
elif (root/'monthly.py').exists():
    run(root,py,'owner-statements/scripts/make_statement.py','--selftest')
elif (root/'practice.py').exists():
    create(root/'.env',(root/'.env.example').read_text(encoding='utf-8-sig'))
    run(root,py,'practice.py')
elif (root/'revenue-manager-plugin').exists():
    path=root/'connections.path'
    if len(sys.argv)>1:
        selected=Path(sys.argv[1]).expanduser().resolve()
        if not (selected/'providers.json').is_file() or not (selected/'connect.py').is_file():raise SystemExit('Select the extracted STR Connections directory.')
        if path.exists() and path.read_text(encoding='utf-8-sig').strip()!=str(selected):raise SystemExit('Already paired. Check connections.path. No pairing changed.')
        create(path,str(selected))
    run(root,py,'revenue-manager-plugin/skills/revenue-manager/fetch/analyze90.py','--inputs','practice.json','--db','practice.sqlite3')
elif (root/'listing-optimizer').exists():
    if len(sys.argv)!=2 or sys.argv[1] not in ('architect','vip','optimizer'):raise SystemExit('Choose architect, vip or optimizer')
    if sys.argv[1]=='optimizer':
        d=root/'listing-optimizer';py=ensure(d)
        create(d/'.env','AIRROI_API_KEY=\nGEMINI_API_KEY=\nHOSPITABLE_TOKEN=\n')
        run(d,py,'scripts/run_pipeline.py','--help')
    else:
        create(root/'solnest-listing-architect'/'.env','FIRECRAWL_API_KEY=\n')
        if sys.argv[1]=='vip':
            d=root/'solnest-vip-listing-audit/scripts'
            run(d,'npm','ci','--ignore-scripts','--no-audit','--no-fund')
            run(d,'node','build.js','schema.example.json')
elif (root/'re-walkthrough-pro').exists():
    create(root/'re-walkthrough-pro'/'.env','APIFY_TOKEN=\n')
    for f in ('ffmpeg','ffprobe','higgsfield','node'):
        print(f,shutil.which(f) or 'missing')
elif (root/'str-ad-spy').exists():
    print('Skill present:',(root/'str-ad-spy/SKILL.md').is_file())
    print('Check ads_library_search in Claude Code. No search or ad change was made.')
print('Local preparation complete. Account access has not been tested.')
