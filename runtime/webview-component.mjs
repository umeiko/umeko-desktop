// Conditional tool-result guidance only. Never injected into system prompts or UI.
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';

export const componentSpec = JSON.parse(await fs.readFile(new URL('./webview-component.json', import.meta.url), 'utf8'));
export const componentDirectory = () => process.env.UMEKO_WEBVIEW_COMPONENT_DIR || path.join(process.env.XDG_DATA_HOME || path.join(os.homedir(), '.local/share'), 'umeko/components');
export async function webviewStatus(config = {}) {
  if (config.display === 'external') return {status:'external',message:config.autoOpen === false ? '用户已选择系统默认浏览器，并关闭提交后自动打开；内容保留在聊天中，点击后打开。' : '用户已选择使用系统默认浏览器打开网页，无需安装或启用内置 WebView。'};
  if (config.available) return {status:'ready'};
  if (process.platform !== 'linux') return {status:'unavailable', message:'当前构建未能加载系统 WebView，请检查应用安装。'};
  if (process.arch !== 'x64' || config.qt && config.qt !== componentSpec.qt) return {status:'unavailable',message:'此组件仅适用于 Qt '+componentSpec.qt+' 的 Linux x64 构建。'};
  if (config.error) return {status:'unavailable',message:'浏览器组件无法加载：'+config.error};
  const directory = config.directory || componentDirectory();
  try {
    const active = JSON.parse(await fs.readFile(path.join(directory, 'active.json'), 'utf8'));
    if (active.sha256 === componentSpec.sha256 && active.id === componentSpec.id && active.directory && active.directory === path.basename(active.directory)) {
      const root=path.join(directory, active.directory), manifest=JSON.parse(await fs.readFile(path.join(root,'manifest.json'),'utf8'));
      if (manifest.id !== componentSpec.id || manifest.qt !== componentSpec.qt) throw Error('Component mismatch');
      await Promise.all(['lib/libQt6WebEngineCore.so.6','libexec/QtWebEngineProcess','plugins/webview/libqtwebview_webengine.so'].map(file=>fs.access(path.join(root,file))));
      return {status:'restart_required', message:'Qt WebEngine 组件已安装，请告知用户在方便时重启 Umeko，然后重新提交网址；不要自动结束 Agent 任务。'};
    }
  } catch {}
  if (config.managedInstalled) {
    return {status:'restart_required', message:'网页预览引擎已安装。请在方便时重启 Umeko。'};
  }
  return {
    status:'component_required', asset:'html-webview',
    instructions:'This link is available in chat. For embedded Linux previews, prepare html-webview in Settings → Agent → Umeko Desktop → Local capability manager or call umeko_desktop localCapabilities.download with id html-webview. Wait for jobs.get to report completion, then tell the user that the component is available after restarting Umeko. Keep the current task running.'
  };
}
