// Regenerate the optional black-cat canvas from a local, pinned MIT source checkout.
const fs = require('node:fs')
const path = require('node:path')
const { execFileSync } = require('node:child_process')
const esbuild = require('../runtime/node_modules/esbuild')

const revision = '97bb22b018258261e760a9103b24315905152ca4'
const checkout = path.resolve(process.argv[2])
if (execFileSync('git', ['-C', checkout, 'rev-parse', 'HEAD'], {encoding:'utf8'}).trim() !== revision)
    throw new Error('Unexpected KuroCat revision')
execFileSync('git', ['-C', checkout, 'diff', '--exit-code', 'HEAD', '--', 'src'])
const source = path.join(checkout, 'src')
const output = path.join(__dirname, '../app/qml/kurocat/Engine.js')
const unused = ['DaFeiYuRenderer', 'AnimeChibi2DRenderer', 'PlazaSprite2DRenderer']
const substitutes = {
    './audio': 'export const catAudio = new Proxy({}, {get:()=>()=>{}}); export const sampleTailYowlMouth=()=>({open:0,width:1});',
    './i18n': 'export const t=()=>"";',
}
async function build() {
    const result = await esbuild.build({
        absWorkingDir: checkout, stdin: {contents:'import { KuroCatEngine } from "./catEngine"; returnClass(KuroCatEngine);', resolveDir:source},
        bundle:true, format:'iife', target:'es2016', write:false,
        plugins:[{name:'qt-black-cat', setup(build) {
            build.onResolve({filter:/^\.\/(audio|i18n|dafeiyuRenderer|animeChibi2dRenderer|plazaSprite2dRenderer)$/},
                args => ({path:args.path,namespace:'inactive'}))
            build.onLoad({filter:/.*/,namespace:'inactive'}, args => ({contents:substitutes[args.path] ||
                unused.map(name => 'export class '+name+' { isActive(){return false} setOnImageReady(){} onKeyUp(){} resetLeftHandForMouse(){} onMouseAction(){} }').join('\n')}))
            build.onLoad({filter:/catEngine\.ts$/}, args => {
                // Qt Canvas has no HTML offscreen canvas. Use the renderer's direct keycap path.
                const original = fs.readFileSync(args.path,'utf8')
                const contents = original.replace(/} else if \(!this\.tailPickerActive\) \{[\s\S]*?} else \{\s*\/\/ Interactive tail-picker mode:/,
                    '} else {\n // Interactive tail-picker mode:').replace('const isTailSelected = selectedTailKeys.has(key.id);',
                    'const isTailSelected = this.tailPickerActive && selectedTailKeys.has(key.id);')
                if (contents === original) throw new Error('Keyboard renderer changed')
                return {contents,loader:'ts',resolveDir:source}
            })
        }}],
    })
    const header = '// Generated from qianyiai/KuroCat '+revision+' (MIT). See LICENSE.\n' +
        'var Kuro = {}; function returnClass(renderer) { Kuro.KuroCatEngine = renderer }\n' +
        'var performance = { now: function() { return Date.now() } }\n' +
        'var window = {devicePixelRatio:1,addEventListener:function(){},clearTimeout:function(){}};\n'
    fs.writeFileSync(output, header+result.outputFiles[0].text)
}
build().catch(error => { console.error(error); process.exitCode = 1 })
