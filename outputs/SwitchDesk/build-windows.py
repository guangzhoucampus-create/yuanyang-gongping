#!/usr/bin/env python3
"""Reproducible offline Windows bundle. Go can run on macOS/Linux/Windows."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import zipfile

VERSION='0.5.4'
PYTHON_VERSION='3.13.16'
PYTHON_SHA256='97dae5274cc54867065e8d5a3226e48c35017ed332a0fdb0e27d5b5821961297'
ROOT=Path(__file__).resolve().parent


def hash_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_pe(path):
    data=path.read_bytes()
    if data[:2]!=b'MZ':raise ValueError(f'Not a Windows executable: {path}')
    offset=struct.unpack_from('<I',data,0x3c)[0]
    if data[offset:offset+4]!=b'PE\0\0' or struct.unpack_from('<H',data,offset+4)[0]!=0x8664:
        raise ValueError(f'Not an x64 PE image: {path}')
    return {'machine':'AMD64','sha256':hash_file(path),'bytes':len(data),'subsystem_id':struct.unpack_from('<H',data,offset+24+68)[0]}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--go',type=Path,required=True)
    parser.add_argument('--python-zip',type=Path,required=True)
    parser.add_argument('--work',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    go=args.go.resolve();python_zip=args.python_zip.resolve();work=args.work.resolve();output=args.output.resolve()
    if hash_file(python_zip)!=PYTHON_SHA256:raise SystemExit('Official Python archive checksum mismatch')
    work.mkdir(parents=True,exist_ok=True);output.mkdir(parents=True,exist_ok=True)
    stage=work/'stage'
    if stage.exists():shutil.rmtree(stage)
    stage.mkdir()
    env=os.environ.copy()
    env.update(GOOS='windows',GOARCH='amd64',CGO_ENABLED='0',GOTOOLCHAIN='local',GOTELEMETRY='off',GOCACHE=str(work/'cache'),GOPATH=str(work/'gopath'))
    module=ROOT/'native/windows'
    if not (module/'rsrc_windows_amd64.syso').is_file():raise SystemExit('Missing Windows manifest/icon resources; generate them with rsrc before building')
    def build(destination,installer=False):
        command=[str(go),'build','-trimpath','-ldflags','-s -w -H windowsgui']
        if installer:command+=['-tags','installer']
        command+=['-o',str(destination),'.']
        subprocess.run(command,cwd=module,env=env,check=True)
        result=verify_pe(destination)
        if result['subsystem_id']!=2:raise ValueError('Expected a GUI executable without a console window')
        if b'asInvoker' not in destination.read_bytes():raise ValueError('Missing non-administrator execution manifest')
        result['execution_level']='asInvoker'
        result['subsystem']='Windows GUI'
        return result
    app=build(stage/'SwitchDesk.exe')
    runtime=stage/'runtime';runtime.mkdir(exist_ok=True)
    with zipfile.ZipFile(python_zip) as archive:
        # This exact official archive is pinned by SHA-256 before extraction.
        archive.extractall(runtime)
    (runtime/'python313._pth').write_text('python313.zip\n.\n../app\n',encoding='ascii')
    verify_pe(runtime/'python.exe');verify_pe(runtime/'python313.dll')
    app_root=stage/'app'
    shutil.copytree(ROOT/'switchdesk',app_root/'switchdesk',dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    licenses=stage/'licenses';licenses.mkdir(exist_ok=True)
    shutil.copytree(ROOT/'legal/licenses',licenses,dirs_exist_ok=True)
    shutil.copy2(ROOT/'LICENSE',licenses/'Yuanyang-PROPRIETARY-LICENSE.txt')
    for name in ('THIRD-PARTY-NOTICES.txt','LEGACY-MIT-0.5.3.txt'):shutil.copy2(ROOT/'legal'/name,licenses/name)
    shutil.copy2(runtime/'LICENSE.txt',licenses/'Python-LICENSE.txt')
    go_license=go.parent.parent/'LICENSE'
    if go_license.is_file():shutil.copy2(go_license,licenses/'Go-LICENSE.txt')
    shutil.copy2(ROOT/'Windows测试说明.md',stage/'Windows测试说明.md')
    manifest={'version':VERSION,'python':PYTHON_VERSION,'architecture':'x64','files':{}}
    for path in sorted(stage.rglob('*')):
        if path.is_file() and path.name!='manifest.json':
            manifest['files'][path.relative_to(stage).as_posix()]=hash_file(path)
    (stage/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    portable=output/f'SwitchDesk-{VERSION}-Windows-x64-Portable.zip'
    with zipfile.ZipFile(portable,'w',zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(stage.rglob('*')):
            if path.is_file():archive.write(path,path.relative_to(stage).as_posix())
    embedded=module/'payload.zip'
    shutil.copy2(portable,embedded)
    try:
        installer=output/f'SwitchDesk-{VERSION}-Setup-x64.exe'
        setup=build(installer,True)
    finally:
        embedded.unlink(missing_ok=True)
    metadata={'version':VERSION,'target':'Windows 10/11 x64','build_host':os.uname().sysname if hasattr(os,'uname') else os.name,
              'python_source':f'https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip',
              'python_archive_sha256':PYTHON_SHA256,'go_version':subprocess.check_output([str(go),'version'],text=True).strip(),
              'application':app,'installer':setup,'portable':{'sha256':hash_file(portable),'bytes':portable.stat().st_size},
              'files':len(manifest['files']),'signed':False,'windows_execution_verified':False}
    (output/f'SwitchDesk-{VERSION}-build.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf-8')
    (output/'SHA256SUMS.txt').write_text('\n'.join(f'{hash_file(p)}  {p.name}' for p in (installer,portable))+'\n',encoding='ascii')
    with zipfile.ZipFile(portable) as archive:
        if archive.testzip():raise ValueError('Portable archive is damaged')
        for name,expected in manifest['files'].items():
            if hashlib.sha256(archive.read(name)).hexdigest()!=expected:raise ValueError(f'Payload mismatch: {name}')
    print(json.dumps(metadata,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
