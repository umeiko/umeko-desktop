"""python -m umeko_plugin_sdk validate|pack|init folder [output.zip]."""
import argparse, json
from pathlib import Path
from .packages import export_package, scaffold_widget, validate

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('operation',choices=['validate','pack','init'])
    parser.add_argument('folder',type=Path)
    parser.add_argument('output',nargs='?',type=Path)
    parser.add_argument('--id',dest='identifier',default='')
    parser.add_argument('--name',default='')
    parser.add_argument('--summary',default='')
    parser.add_argument('--ui',choices=['qml','html'],default='qml')
    parser.add_argument('--lifecycle',choices=['session','application'],default='session')
    args=parser.parse_args()
    if args.operation=='init':
        identifier=args.identifier or args.folder.name.lower().replace('_','-')
        created=scaffold_widget(args.folder,identifier,name=args.name,summary=args.summary,ui=args.ui,lifecycle=args.lifecycle)
        manifest=created['manifest']
        print(json.dumps({'ok':True,'id':manifest['id'],'version':manifest['version'],'path':created['path']},ensure_ascii=False))
        return
    if args.operation=='pack':
        if not args.output:parser.error('pack requires output.zip')
        packed=export_package(args.folder,args.output)
        manifest=packed['manifest']
        print(json.dumps({'ok':True,'id':manifest['id'],'version':manifest['version'],'path':packed['path'],'size':packed['size']},ensure_ascii=False))
        return
    manifest,_,_=validate(args.folder,ignore_junk=True)
    print(json.dumps({'ok':True,'id':manifest['id'],'version':manifest['version']},ensure_ascii=False))
if __name__=='__main__':main()
