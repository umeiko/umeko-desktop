// Shared by the native and Python editions. Runs only against portable bundles.
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import path from 'node:path';
import https from 'node:https';
import http from 'node:http';
import net from 'node:net';
import os from 'node:os';
import tls from 'node:tls';
import {once} from 'node:events';
import {createHash, randomUUID} from 'node:crypto';
import {createGunzip, createInflateRaw, crc32} from 'node:zlib';
import {Readable, Transform} from 'node:stream';
import {pipeline} from 'node:stream/promises';
import {fileURLToPath} from 'node:url';
import {spawn, spawnSync} from 'node:child_process';
import {createInterface} from 'node:readline';
import {acquireUpdateLock, cleanupStartup, updateLockBusyMessage, updateLockPath} from './update-cleanup.mjs';

const MAX_ARCHIVE = 2 * 1024 ** 3, MAX_EXPANDED = 8 * 1024 ** 3;
const MAX_DOWNLOAD_CONNECTIONS = 6;
const MIN_SEGMENT_BYTES = 2 * 1024 * 1024;
const MAX_SEGMENT_BYTES = 16 * 1024 * 1024;
const MAX_DOWNLOAD_SEGMENTS = 64;
const DEFAULT_CONNECT_TIMEOUT = 15000;
const DEFAULT_IDLE_TIMEOUT = 20000;
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

export function selectDownloadConcurrency(totalBytes, requestedConnections) {
  if (Number.isSafeInteger(requestedConnections) && requestedConnections > 0) {
    return Math.max(1, Math.min(MAX_DOWNLOAD_CONNECTIONS, requestedConnections));
  }
  if (totalBytes < 8 * 1024 * 1024) return 1;
  return Math.max(1, Math.min(MAX_DOWNLOAD_CONNECTIONS, Math.floor(totalBytes / MIN_SEGMENT_BYTES)));
}

export function selectSegmentCount(totalBytes, concurrency) {
  if (concurrency <= 1) return 1;
  const bounded = Math.ceil(totalBytes / MAX_SEGMENT_BYTES);
  return Math.min(MAX_DOWNLOAD_SEGMENTS, Math.max(concurrency, bounded));
}
let logFile;
const emit = value => {
  const line = JSON.stringify(value) + '\n';
  if (logFile) {try {fs.appendFileSync(logFile,line,{mode:0o600});} catch {}}
  process.stdout.write(line);
};
let lastState = '', lastStatus = 0;
const status = (state, message, progress = -1, extra = {}) => {
  if (state === 'extracting' && lastState === state && Date.now() - lastStatus < 100) return;
  lastState = state; lastStatus = Date.now(); emit({state, message, progress, ...extra});
};
const exists = file => fsp.lstat(file).then(() => true, () => false);
const readJSON = async file => JSON.parse(await fsp.readFile(file, 'utf8'));
const writeJSON = (file, data) => fsp.writeFile(file, JSON.stringify(data), {mode: 0o600});
export const platformKey = () => `${{win32:'windows',darwin:'macos',linux:'linux'}[process.platform]}-${process.arch === 'arm64' ? 'arm64' : 'x64'}`;

function releaseURL(url, repo, tag, allowedOrigin = '') {
  if (allowedOrigin) {
    if (typeof url !== 'string') throw Error('更新包地址无效');
    let parsed;
    try { parsed = new URL(url); } catch { throw Error('更新包地址无效'); }
    if (!['http:', 'https:'].includes(parsed.protocol) || parsed.origin !== allowedOrigin || parsed.username || parsed.password || parsed.hash) {
      throw Error('更新包地址无效');
    }
    return url;
  }
  const prefix = `https://github.com/umeiko/${repo}/releases/download/${encodeURIComponent(tag)}/`;
  if (typeof url !== 'string' || !url.startsWith(prefix) || new URL(url).hash) throw Error('更新包地址无效');
  return url;
}
export function selectAsset(assets, repo, tag, platform = platformKey()) {
  if (!Array.isArray(assets)) throw Error('发布资源列表无效');
  const prefix = repo.endsWith('-cpp') ? `UmekoCpp-${tag}-` : `Umeko-${tag.replace(/^v/, '')}-`;
  const suffix = platform.startsWith('linux-') ? '.tar.gz' : '.zip';
  const found = assets.filter(a => typeof a.name === 'string' && a.name.startsWith(prefix) &&
    (repo.endsWith('-cpp') ? a.name === prefix + platform + suffix :
      (a.name.startsWith(prefix + platform + '-') && a.name.endsWith(suffix) && /^[a-f0-9]{7,40}$/.test(a.name.slice((prefix + platform + '-').length, -suffix.length)))));
  if (found.length !== 1) throw Error('未找到唯一匹配当前系统与架构的更新包，请查看发布页');
  const asset = found[0];
  if (!Number.isSafeInteger(asset.size) || asset.size <= 0 || asset.size > MAX_ARCHIVE) throw Error('更新包大小无效');
  releaseURL(asset.browser_download_url, repo, tag);
  const checksum = assets.find(a => a.name === asset.name + '.sha256');
  if (checksum) releaseURL(checksum.browser_download_url, repo, tag);
  if (!/^sha256:[a-f0-9]{64}$/i.test(asset.digest || '') && !checksum) throw Error('发布包缺少 SHA-256 校验信息');
  return {name:asset.name, url:asset.browser_download_url, bytes:asset.size,
    sha256:/^sha256:[a-f0-9]{64}$/i.test(asset.digest || '') ? asset.digest.slice(7).toLowerCase() : '', checksumUrl:checksum?.browser_download_url || ''};
}

// The host resolves desktop / PAC settings. Credentials stay in child environment,
// never in persisted jobs, progress events, URLs in the UI, or updater logs.
export function updateCertificates(read = tls.getCACertificates) {
  const defaults = read ? read('default') : tls.rootCertificates;
  // The bundled Node otherwise ignores roots installed by enterprise IT in
  // Windows / macOS. Keep Mozilla and explicitly configured extra CAs as well.
  let system = [];
  try { system = read ? read('system') : []; } catch {}
  return [...new Set([...defaults, ...system])];
}
let trustedCertificates;
const certificateError = error => ['SELF_SIGNED_CERT_IN_CHAIN','DEPTH_ZERO_SELF_SIGNED_CERT','UNABLE_TO_GET_ISSUER_CERT_LOCALLY','UNABLE_TO_VERIFY_LEAF_SIGNATURE','CERT_HAS_EXPIRED','CERT_NOT_YET_VALID','ERR_TLS_CERT_ALTNAME_INVALID','CERT_REVOKED'].includes(error?.code);
const routeError = error => certificateError(error) || error?.code==='PROXY' && [502,503,504].includes(error.proxyStatus) || ['ECONNRESET','ECONNREFUSED','ETIMEDOUT','EHOSTUNREACH','ENETUNREACH','EAI_AGAIN','ENOTFOUND','ERR_SSL_WRONG_VERSION_NUMBER','ERR_SSL_PACKET_LENGTH_TOO_LONG'].includes(error?.code);
function certificateMessage(error) {
  if (['CERT_HAS_EXPIRED','CERT_NOT_YET_VALID'].includes(error.code)) return '更新服务器证书的有效期异常，请检查系统时间或联系网络管理员';
  if (error.code === 'ERR_TLS_CERT_ALTNAME_INVALID') return '更新服务器证书与访问域名不匹配，请检查网络代理或联系网络管理员';
  if (error.code === 'CERT_REVOKED') return '更新服务器证书已被撤销，请联系网络管理员';
  return '无法验证更新服务器证书（已使用系统信任证书），请将内网根证书安装到系统受信任的根证书颁发机构后重试';
}
export function webTlsOptions(version) {
  return version === '1.2' ? { minVersion: 'TLSv1.2', maxVersion: 'TLSv1.2' } : {};
}

export async function proxyTunnel(proxy, target, signal, timeout, ca, connectHeaders = {}, tlsVersion) {
  const port=Number(target.port || (target.protocol === 'http:' ? 80 : 443)), hostname=target.hostname.replace(/^\[|\]$/g,'');
  if (proxy.protocol==='http:' || proxy.protocol==='https:') {
    return new Promise((resolve,reject)=>{
      const headers={...connectHeaders,Host:`${target.hostname}:${port}`};
      if(proxy.username || proxy.password)headers['Proxy-Authorization']='Basic '+Buffer.from(decodeURIComponent(proxy.username)+':'+decodeURIComponent(proxy.password)).toString('base64');
      const connect=(proxy.protocol==='https:'?https:http).request(proxy,{method:'CONNECT',path:`${target.hostname}:${port}`,headers,signal,agent:false,ca,rejectUnauthorized:true,
        ...webTlsOptions(tlsVersion)});
      const timer=setTimeout(()=>connect.destroy(Object.assign(Error('系统代理连接超时'),{code:'ETIMEDOUT'})),timeout);
      connect.on('error',e=>{clearTimeout(timer);reject(e);});
      connect.on('connect',(res,socket,head)=>{
        clearTimeout(timer);
        if(res.statusCode!==200){
          socket.destroy();
          if (connectHeaders['X-Umeko-Web-Tunnel'] && res.headers['x-umeko-proxy-error'] === 'SSPI') {
            reject(Object.assign(Error('Windows proxy authentication failed. Check the login and proxyAuth in web_tools_config.'),
              {code:'PROXY_SSPI',stage:'proxy',retryable:false}));
            return;
          }
          const authSchemes = [...new Set(Array.from(String(res.headers['proxy-authenticate'] || '')
            .matchAll(/(?:^|,)\s*(Basic|Digest|Negotiate|NTLM)\b/gi), match => match[1].toLowerCase()))];
          reject(Object.assign(Error(`系统代理返回 HTTP ${res.statusCode}`),
            {code:'PROXY',proxyStatus:res.statusCode,authSchemes,retryable:false}));
          return;
        }
        if(head.length)socket.unshift(head);
        resolve(socket);
      });
      connect.end();
    });
  }
  if(!['socks5:','socks5h:'].includes(proxy.protocol))throw Object.assign(Error('系统代理协议不受支持'),{code:'PROXY',retryable:false});
  const socket=net.connect({host:proxy.hostname.replace(/^\[|\]$/g,''),port:Number(proxy.port || 1080)});
  const abort=()=>socket.destroy(Object.assign(Error('下载已暂停'),{code:'ABORT_ERR'}));
  signal?.addEventListener('abort',abort,{once:true});
  const timer=setTimeout(()=>socket.destroy(Object.assign(Error('系统代理连接超时'),{code:'ETIMEDOUT'})),timeout);
  try {
    // Read exactly N bytes without consuming a subsequent protocol frame.
    const read=async count=>{
      let chunks=[],left=count;
      while(left){let chunk=socket.read(left);if(chunk){chunks.push(chunk);left-=chunk.length;continue;}if(socket.destroyed)throw Error('SOCKS 代理连接已关闭');await once(socket,'readable');}
      return Buffer.concat(chunks);
    };
    await once(socket,'connect');
    const user=Buffer.from(decodeURIComponent(proxy.username)),pass=Buffer.from(decodeURIComponent(proxy.password));
    if(user.length>255 || pass.length>255)throw Error('SOCKS 代理凭据无效');
    socket.write(user.length?Buffer.from([5,2,0,2]):Buffer.from([5,1,0]));
    const greeting=await read(2);
    if(greeting[0]!==5 || ![0,2].includes(greeting[1]))throw Error('SOCKS 代理拒绝认证');
    if(greeting[1]===2){socket.write(Buffer.concat([Buffer.from([1,user.length]),user,Buffer.from([pass.length]),pass]));if((await read(2))[1]!==0)throw Error('SOCKS 代理认证失败');}
    const host=Buffer.from(hostname);
    if(host.length>255)throw Error('SOCKS 目标地址无效');
    // Proxy resolves the domain, avoiding DNS failures outside the proxy.
    socket.write(Buffer.concat([Buffer.from([5,1,0,3,host.length]),host,Buffer.from([port>>8,port&255])]));
    const reply=await read(4);
    if(reply[0]!==5 || reply[1]!==0)throw Error('SOCKS 代理连接失败');
    const length=reply[3]===1?4:reply[3]===4?16:reply[3]===3?(await read(1))[0]:-1;
    if(length<0)throw Error('SOCKS 代理响应无效');
    await read(length+2);return socket;
  } catch(e){socket.destroy();throw e;}
  finally {clearTimeout(timer);signal?.removeEventListener('abort',abort);}
}
async function requestOnRoute(url, options, redirects = 0) {
  if (redirects && options.rejectRedirects) throw Error("Redirect blocked");
  const parsed=new URL(url);
  const allowHttp = options.allowHttp === true;
  const schemeOk = parsed.protocol === 'https:' || (allowHttp && parsed.protocol === 'http:');
  if(!schemeOk || parsed.username || parsed.password || redirects>6)throw Error('下载重定向无效');
  if(options.initialProtocol === 'https:' && parsed.protocol !== 'https:')throw Error('下载重定向无效');
  const nextOptions = options.initialProtocol ? options : {...options, initialProtocol: parsed.protocol};
  const address=options.proxy;
  const ca = options.ca ?? (trustedCertificates ??= updateCertificates());
  const timeout = options.connectTimeout ?? DEFAULT_CONNECT_TIMEOUT;
  const idleTimeout = options.idleTimeout ?? DEFAULT_IDLE_TIMEOUT;
  const isHttps = parsed.protocol === 'https:';
  let agent = isHttps ? (options.httpsAgent ?? options.agent ?? false) : (options.httpAgent ?? options.agent ?? false);
  if(address){
    const proxy=new URL(address);
    if (isHttps) {
      agent=new https.Agent({keepAlive:false});
      agent.createConnection=(opts,callback)=>{
        proxyTunnel(proxy,parsed,options.signal,timeout,ca).then(socket=>{
          if(options.signal?.aborted){socket.destroy();callback(Object.assign(Error('下载已暂停'),{code:'ABORT_ERR'}));return;}
          const secure=tls.connect({...opts,socket,ca,rejectUnauthorized:true,servername:net.isIP(parsed.hostname)?undefined:parsed.hostname});
          callback(null,secure);
        },callback);
      };
    } else if (proxy.protocol === 'socks5:' || proxy.protocol === 'socks5h:') {
      agent=new http.Agent({keepAlive:false});
      agent.createConnection=(opts,callback)=>{
        proxyTunnel(proxy,parsed,options.signal,timeout,ca).then(socket=>{
          if(options.signal?.aborted){socket.destroy();callback(Object.assign(Error('下载已暂停'),{code:'ABORT_ERR'}));return;}
          callback(null,socket);
        },callback);
      };
    } else if (proxy.protocol === 'http:' || proxy.protocol === 'https:') {
      const headers = {'User-Agent':'Umeko-Updater','Accept-Encoding':'identity',Host:parsed.host,...options.headers};
      if (proxy.username || proxy.password) headers['Proxy-Authorization']='Basic '+Buffer.from(decodeURIComponent(proxy.username)+':'+decodeURIComponent(proxy.password)).toString('base64');
      return new Promise((resolve,reject)=>{
        const transport = proxy.protocol === 'https:' ? https : http;
        const req=transport.request({
          hostname:proxy.hostname.replace(/^\[|\]$/g,''), port:Number(proxy.port || (proxy.protocol==='https:'?443:80)),
          method:'GET', path:parsed.href, agent:false, ca, rejectUnauthorized:true, signal:options.signal, headers
        },res=>{
          clearTimeout(deadline);
          if([301,302,303,307,308].includes(res.statusCode)){
            if(options.rejectRedirects){res.destroy();reject(Error("Redirect blocked"));return;}
            res.resume();
            try{requestOnRoute(new URL(res.headers.location,url).href,nextOptions,redirects+1).then(resolve,reject);}catch{reject(Error('下载重定向地址无效'));}
          } else resolve(res);
        });
        const deadline=setTimeout(()=>req.destroy(Object.assign(Error('下载连接超时'),{code:'ETIMEDOUT'})),timeout);
        req.setTimeout(idleTimeout,()=>req.destroy(Object.assign(Error('下载连接超时'),{code:'ETIMEDOUT'})));
        req.on('error',error=>{clearTimeout(deadline);reject(error);});
        req.end();
      });
    }
  }
  return new Promise((resolve,reject)=>{
    const req=(isHttps ? https : http).get(parsed,{agent,...(isHttps ? {ca,rejectUnauthorized:true} : {}),signal:options.signal,headers:{'User-Agent':'Umeko-Updater','Accept-Encoding':'identity',...options.headers}},res=>{
      clearTimeout(deadline);
      if([301,302,303,307,308].includes(res.statusCode)){
        if(options.rejectRedirects){res.destroy();reject(Error("Redirect blocked"));return;}
        res.resume();
        try{requestOnRoute(new URL(res.headers.location,url).href,nextOptions,redirects+1).then(resolve,reject);}catch{reject(Error('下载重定向地址无效'));}
      } else resolve(res);
    });
    const deadline=setTimeout(()=>req.destroy(Object.assign(Error('下载连接超时'),{code:'ETIMEDOUT'})),timeout);
    req.setTimeout(idleTimeout,()=>req.destroy(Object.assign(Error('下载连接超时'),{code:'ETIMEDOUT'})));
    req.on('error',error=>{clearTimeout(deadline);reject(error);});
  });
}
export async function withUpdateRoutes(operation, options = {}) {
  const environment=options.environment || process.env;
  const configured=options.proxy ?? environment.UMEKO_UPDATE_PROXY ?? environment.https_proxy ?? environment.HTTPS_PROXY ?? environment.all_proxy ?? environment.ALL_PROXY ?? environment.http_proxy ?? environment.HTTP_PROXY ?? '';
  const network=options.network || {};
  // An explicit per-call route and NO_PROXY remain authoritative. Only the
  // updater's automatic system-proxy mode has a direct fallback.
  let routes = configured && options.proxy === undefined ? [configured, ''] : [configured];
  if (network.preferred !== undefined && routes.includes(network.preferred)) routes = [network.preferred, ...routes.filter(route=>route!==network.preferred)];
  const attempts=[];
  let trustFailure;
  for (let i=0;i<routes.length;i++) {
    const proxy=routes[i], route=proxy ? '系统代理' : '直连';
    if (options.signal?.aborted) throw Object.assign(Error('下载已暂停'),{code:'ABORT_ERR'});
    network.route=route;
    options.onRoute?.(route, i > 0);
    try {
      const response=await operation(proxy);
      network.preferred=proxy;
      return response;
    } catch (error) {
      if (options.signal?.aborted || ['ABORT_ERR','PAUSED'].includes(error.code)) throw error;
      if (certificateError(error)) trustFailure=error;
      attempts.push({route,code:error.code || 'NETWORK'});
      if ((error.routeUnavailable || routeError(error)) && i+1<routes.length) continue;
      const failure=trustFailure || error;
      if (trustFailure) { failure.message=certificateMessage(trustFailure); failure.retryable=false; }
      // Route names and stable error codes are safe to show; proxy URLs and
      // credentials never enter the diagnostic or download state.
      if (attempts.length>1) failure.message += '（'+attempts.map(a=>a.route+': '+a.code).join('；')+'）';
      failure.routes=attempts;
      throw failure;
    }
  }
}
export function updateRequest(url, options = {}) {
  return withUpdateRoutes(proxy=>requestOnRoute(url,{...options,proxy}),options);
}
const request=updateRequest;
async function digest(file) {
  const hash = createHash('sha256');
  for await (const chunk of fs.createReadStream(file)) hash.update(chunk);
  return hash.digest('hex');
}
const downloadError = (message, code, retryable = false) => Object.assign(Error(message), {code, retryable});
function pauseCheck(signal) { if (signal?.aborted) throw downloadError('下载已暂停，进度已保存', 'PAUSED'); }
async function safeDirectory(directory) {
  await fsp.mkdir(directory, {recursive:true,mode:0o700});
  const info = await fsp.lstat(directory);
  if (!info.isDirectory() || info.isSymbolicLink()) throw downloadError('下载缓存目录无效', 'CACHE');
}
async function partSize(file, maximum) {
  try {
    const info = await fsp.lstat(file);
    if (!info.isFile() || info.isSymbolicLink()) throw downloadError('下载缓存文件无效', 'CACHE');
    if (info.size > maximum) {await fsp.rm(file); return 0;}
    return info.size;
  } catch (e) {if (e.code === 'ENOENT') return 0; throw e;}
}
async function waitRetry(ms, signal) {
  pauseCheck(signal);
  await new Promise((resolve,reject) => {
    const finish = () => {signal?.removeEventListener('abort',abort); resolve();};
    const timer = setTimeout(finish,ms);
    const abort = () => {clearTimeout(timer);reject(downloadError('下载已暂停，进度已保存','PAUSED'));};
    signal?.addEventListener('abort',abort,{once:true});
  });
}
// Persistent parts are keyed by the pinned SHA, never by a signed redirect URL.
// All I/O and hashing run in the updater process, away from the Qt GUI thread.
export async function download(job, fetch = request, options = {}) {
  const network={};
  const allowedOrigin = typeof job.allowedOrigin === 'string' ? job.allowedOrigin : '';
  const allowHttp = allowedOrigin.startsWith('http://');
  const extraHeaders = job.headers && typeof job.headers === 'object' ? job.headers : {};
  const connectTimeout = options.connectTimeout ?? job.connectTimeout;
  const idleTimeout = options.idleTimeout ?? job.idleTimeout;
  let directHttpAgent, directHttpsAgent;
  if (fetch===request) {
    directHttpAgent = new http.Agent({keepAlive:true, maxSockets:MAX_DOWNLOAD_CONNECTIONS + 2});
    directHttpsAgent = new https.Agent({keepAlive:true, maxSockets:MAX_DOWNLOAD_CONNECTIONS + 2});
    fetch=(url,config)=>request(url,{
      ...config, allowHttp, httpAgent:directHttpAgent, httpsAgent:directHttpsAgent,
      ...(connectTimeout !== undefined ? {connectTimeout} : {}),
      ...(idleTimeout !== undefined ? {idleTimeout} : {}),
      headers:{...extraHeaders,...config?.headers}, network,
      onRoute:(route,fallback)=>{
        if(fallback)status('downloading',route==='直连'?'系统代理连接失败，正在尝试直连…':'直连失败，正在尝试系统代理…',-1,{route});
      },
    });
  }
  try {
  const a = job.asset || selectAsset(job.assets || [], job.repo, job.version);
  if (!a || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$/.test(a.name) || !Number.isSafeInteger(a.bytes) || a.bytes <= 0 || a.bytes > MAX_ARCHIVE) throw Error('更新包信息无效');
  releaseURL(a.url, job.repo, job.version, allowedOrigin);
  const signal = options.signal;
  let sha = a.sha256;
  if (!/^[a-f0-9]{64}$/.test(sha || '')) {
    releaseURL(a.checksumUrl, job.repo, job.version, allowedOrigin);
    const res = await fetch(a.checksumUrl,{signal}); let raw = '';
    if (res.statusCode && res.statusCode !== 200) {res.destroy();throw Error('无法获取更新包校验信息');}
    for await (const chunk of res) {raw += chunk; if (raw.length > 4096) throw Error('校验文件过大');}
    const match = /^([a-f0-9]{64})\s+\*?(.+?)\s*$/i.exec(raw);
    if (!match || match[2] !== a.name) throw Error('SHA-256 文件内容无效');
    sha = match[1].toLowerCase();
  }
  await fsp.mkdir(job.cache,{recursive:true,mode:0o700});
  const parent = path.join(job.cache,'.umeko-downloads'), cache = path.join(parent,sha);
  await safeDirectory(parent); await safeDirectory(cache);
  const lockFile = path.join(cache,'lock.json'), lockToken = randomUUID();
  for (let lockAttempt = 0; ; lockAttempt++) {
    try {
      const lock = await fsp.open(lockFile,'wx',0o600);
      await lock.writeFile(JSON.stringify({pid:process.pid,token:lockToken}));await lock.close();
      break;
    } catch (error) {
      if (error.code !== 'EEXIST' || lockAttempt >= 1) throw error;
      const info = await fsp.lstat(lockFile);
      if (!info.isFile() || info.isSymbolicLink()) throw Error('下载缓存锁无效');
      const lock = await readJSON(lockFile);
      if (!Number.isSafeInteger(lock.pid) || lock.pid <= 0) throw Error('下载缓存锁无效');
      try {process.kill(lock.pid,0);throw Error('另一个窗口正在下载此更新，请稍后继续');}
      catch (e) {if(e.code !== 'ESRCH') throw e;}
      await fsp.rm(lockFile,{force:true});
    }
  }
  let parts = [], received = 0, speed = 0, lastBytes = 0, lastTime = Date.now(), timer;
  let complete = false, retries = 0, message = '正在下载更新包…';
  let activeConcurrency = 1;
  const progress = () => Math.min(0.99,received/a.bytes);
  const report = (state='downloading', text=message) => {
    const now=Date.now(), elapsed=(now-lastTime)/1000;
    if (elapsed >= .2) {const sample=Math.max(0,received-lastBytes)/elapsed;speed=speed ? speed*.5+sample*.5 : sample;lastTime=now;lastBytes=received;}
    status(state,text,progress(),{received,total:a.bytes,speed:state==='downloading'?Math.round(speed):0,eta:speed>0?Math.ceil((a.bytes-received)/speed):-1,retries,resumable:received>0,connections:activeConcurrency,...(network.route?{route:network.route}:{})});
  };
  const maximumAttempts = Math.max(1,Math.min(6,job.maxAttempts || 5));
  const delayBase = Math.max(1,Math.min(2000,job.retryDelay || 800));
  const header = (res,key) => res.headers?.[key.toLowerCase()] || '';
  const isThrottleError = error => Boolean(error && (error.code === 'HTTP_429' || error.code === 'HTTP_503'));
  function validateResponse(res,start,end,single) {
    const code=res.statusCode || 200;
    if (code===416) throw downloadError('服务器不支持当前续传请求','RANGE_UNSUPPORTED');
    if (code!==200 && code!==206) {
      const error=downloadError(code===404?'此版本更新包已不可用，请重新检查更新':`下载服务器返回 HTTP ${code}`,`HTTP_${code}`,[403,408,429,500,502,503,504].includes(code));
      error.retryAfter=Math.min(30000,Math.max(0,Number(header(res,'retry-after'))*1000 || 0));throw error;
    }
    if (header(res,'content-encoding') && header(res,'content-encoding')!=='identity') throw downloadError('下载服务器返回了不支持的编码','RESPONSE');
    if (code===200) {
      if (!single) throw downloadError('服务器不支持分段续传','RANGE_UNSUPPORTED');
      const length=header(res,'content-length');
      if (length && Number(length)!==a.bytes) throw downloadError('更新包大小与发布信息不一致','SIZE');
      return 0; // The server ignored Range; overwrite this part instead of appending.
    }
    const range=/^bytes (\d+)-(\d+)\/(\d+)$/.exec(header(res,'content-range'));
    if (!range || Number(range[1])!==start || Number(range[2])!==end || Number(range[3])!==a.bytes) throw downloadError('服务器返回的续传范围无效','RANGE');
    const length=header(res,'content-length');
    if (length && Number(length)!==end-start+1) throw downloadError('服务器返回的续传长度无效','RANGE');
    return start;
  }
  async function transfer(part, localSignal, initial=null, pool=null) {
    for (let attempt=0;attempt<maximumAttempts;attempt++) {
      pauseCheck(signal);pauseCheck(localSignal);
      let response=initial;initial=null;
      try {
        if (part.size===part.length) return {yielded:false};
        if (pool) await pool.waitThrottle(localSignal);
        const start=part.start+part.size, end=part.start+part.length-1;
        response ||= await fetch(a.url,{signal:localSignal,headers:{Range:`bytes=${start}-${end}`}});
        const offset=validateResponse(response,start,end,part.single);
        if (offset===0 && part.size>0) {received-=part.size;part.size=0;await fsp.truncate(part.file,0);}
        const flags=fs.constants.O_WRONLY|fs.constants.O_CREAT|fs.constants.O_APPEND|(fs.constants.O_NOFOLLOW || 0);
        const file=await fsp.open(part.file,flags,0o600);
        try {
          message='正在下载更新包…';
          for await (const chunk of response) {
            pauseCheck(signal);pauseCheck(localSignal);
            if (part.size+chunk.length>part.length) throw downloadError('更新包超过预期大小','SIZE');
            let offset=0;
            while(offset<chunk.length) {const {bytesWritten}=await file.write(chunk,offset,chunk.length-offset);if(!bytesWritten)throw downloadError('无法保存更新包，请检查磁盘空间和权限','DISK');offset+=bytesWritten;part.size+=bytesWritten;received+=bytesWritten;}
          }
        } finally {await file.close();}
        if (part.size!==part.length) throw downloadError('下载连接中断，已保存当前进度','SHORT_READ',true);
        return {yielded:false};
      } catch (e) {
        response?.destroy();pauseCheck(signal);pauseCheck(localSignal);
        if (pool && !part.single && isThrottleError(e)) {
          const delay = e.retryAfter || Math.min(10000, delayBase * 2 ** attempt);
          const steppedDown = pool.onThrottle(delay);
          if (pool.yieldPart(part)) return {yielded:true};
          if (steppedDown && attempt + 1 < maximumAttempts) {
            retries++;message='服务器繁忙，已自动调整下载并发…';report();
            await waitRetry(delay,localSignal);
            continue;
          }
        }
        // Network stream failures may have no explicit retryable field.
        const retryable=e.retryable !== false && (e.retryable || ['ECONNRESET','ETIMEDOUT','EPIPE','ECONNREFUSED','EAI_AGAIN','ENOTFOUND','ERR_STREAM_PREMATURE_CLOSE','UND_ERR_SOCKET'].includes(e.code) || /TLS|socket|network|fetch failed/i.test(e.message));
        if (!retryable || attempt+1>=maximumAttempts) throw e;
        retries++;message='连接中断，正在自动重连…';report();
        await waitRetry(e.retryAfter || Math.min(10000,delayBase*2**attempt),localSignal);
      }
    }
  }
  const planFile = path.join(cache, 'plan.json');
  async function readSavedSegments() {
    try {
      const info = await fsp.lstat(planFile);
      if (!info.isFile() || info.isSymbolicLink()) return 0;
      const saved = await readJSON(planFile);
      if (saved && saved.bytes === a.bytes && Number.isSafeInteger(saved.segments)
          && saved.segments >= 1 && saved.segments <= MAX_DOWNLOAD_SEGMENTS) {
        return saved.segments;
      }
    } catch {}
    return 0;
  }
  async function makeParts(single) {
    const desiredConcurrency = single ? 1 : selectDownloadConcurrency(a.bytes, job.connections);
    activeConcurrency = desiredConcurrency;
    let count = single ? 1 : selectSegmentCount(a.bytes, desiredConcurrency);
    if (!single) {
      const savedCount = await readSavedSegments();
      if (savedCount > 0) {
        count = savedCount;
      } else {
        for (const name of await fsp.readdir(cache)) {
          if (/^part-\d+$/.test(name)) await fsp.rm(path.join(cache, name), {force:true});
        }
        await writeJSON(planFile, {bytes: a.bytes, segments: count}).catch(()=>{});
      }
    }
    parts=[];
    for(let i=0;i<count;i++) {
      const start=Math.floor(a.bytes*i/count), end=Math.floor(a.bytes*(i+1)/count);
      const file=path.join(cache,single?'full.part':`part-${i}`);
      parts.push({file,start,length:end-start,size:await partSize(file,end-start),single});
    }
    received=parts.reduce((sum,p)=>sum+p.size,0);lastBytes=received;lastTime=Date.now();
  }
  try {
    pauseCheck(signal);
    // Reuse an already verified archive; never overwrite an unrelated user's file.
    let archive=path.join(job.cache,a.name), number=1;
    while(await exists(archive)) {
      const info=await fsp.lstat(archive);
      if(info.isFile()&&!info.isSymbolicLink()&&info.size===a.bytes&&await digest(archive)===sha) {
        status('ready','SHA-256 校验通过，可以安装新版本。',1,{archive,sha256:sha,name:a.name,version:job.version,received:a.bytes,total:a.bytes});complete=true;return;
      }
      const ext=path.extname(a.name);archive=path.join(job.cache,path.basename(a.name,ext)+'-'+(number++)+ext);
    }
    const desired = selectDownloadConcurrency(a.bytes, job.connections);
    let single=await exists(path.join(cache,'full.part')) || desired===1;
    await makeParts(single);report();timer=setInterval(()=>report(),400);
    const run = async () => {
      const group=new AbortController();
      const abort=()=>group.abort();signal?.addEventListener('abort',abort,{once:true});
      let failure;
      try {
        // Validate the first response before starting the other connections.
        const pending=parts.filter(p=>p.size<p.length);
        const first=pending.shift();
        let initial;
        if(first) {
          for(let attempt=0;;attempt++) {
            pauseCheck(signal);
            try {
              initial=await fetch(a.url,{signal:group.signal,headers:{Range:`bytes=${first.start+first.size}-${first.start+first.length-1}`}});
              validateResponse(initial,first.start+first.size,first.start+first.length-1,single);
              if (!single && header(initial, 'accept-ranges').toLowerCase() === 'none') {
                initial.destroy();
                throw downloadError('服务器不支持分段续传', 'RANGE_UNSUPPORTED');
              }
              break;
            }
            catch(e) {
              initial?.destroy();
              if (isThrottleError(e) && activeConcurrency > 1) {
                activeConcurrency = Math.max(1, Math.floor(activeConcurrency / 2));
                message = '服务器繁忙，已自动调整下载并发…';
              }
              if(e.code==='RANGE_UNSUPPORTED'||e.retryable===false||['RANGE','SIZE','RESPONSE'].includes(e.code)||attempt+1>=maximumAttempts)throw e;
              retries++;if (!isThrottleError(e)) message='连接中断，正在自动重连…';report();
              await waitRetry(e.retryAfter || Math.min(10000,delayBase*2**attempt),signal);
            }
          }
        }
        if (!first) return;
        const queue=[...pending];
        const workerCount=single?1:Math.max(1,Math.min(activeConcurrency,1+queue.length));
        let activeWorkers=workerCount, throttleUntil=0;
        const pool={
          onThrottle(delayMs) {
            const now=Date.now();
            throttleUntil=Math.max(throttleUntil,now+delayMs);
            if (activeConcurrency > 1 && activeWorkers <= activeConcurrency) {
              activeConcurrency=Math.max(1,Math.floor(activeConcurrency/2));
              return true;
            }
            return false;
          },
          yieldPart(part) {
            if (activeWorkers > activeConcurrency && activeWorkers > 1) {
              queue.unshift(part);
              activeWorkers--;
              return true;
            }
            return false;
          },
          async waitThrottle(localSignal) {
            const waitMs=throttleUntil-Date.now();
            if (waitMs > 0) await waitRetry(waitMs, localSignal);
          },
        };
        const worker = async (firstPart, firstResponse) => {
          let yielded=false;
          try {
            let current=firstPart, response=firstResponse;
            while (!failure && !group.signal.aborted) {
              if (!current) {
                if (activeWorkers > activeConcurrency && activeWorkers > 1) {
                  activeWorkers--;
                  yielded=true;
                  return;
                }
                current=queue.shift();
                if (!current) return;
              }
              const outcome=await transfer(current,group.signal,response,single?null:pool);
              response=null;
              if (outcome?.yielded) {
                yielded=true;
                return;
              }
              current=null;
            }
          } catch (e) {
            failure ||= e;
            group.abort();
            throw e;
          } finally {
            if (!yielded) activeWorkers--;
          }
        };
        const tasks=[worker(first,initial)];
        for (let i=1;i<workerCount;i++) tasks.push(worker(null,null));
        await Promise.all(tasks.map(p=>p.catch(()=>{})));
        if(failure)throw failure;
        if(queue.length > 0 || !parts.every(p=>p.size===p.length)) {
          throw downloadError('下载分段未完整完成，请重试','INCOMPLETE',true);
        }
      } finally {signal?.removeEventListener('abort',abort);group.abort();}
    };
    try {await run();}
    catch(e) {
      pauseCheck(signal);
      if(e.code!=='RANGE_UNSUPPORTED')throw e;
      message='服务器不支持分段续传，正在使用单连接下载…';
      for(const p of parts)await fsp.rm(p.file,{force:true});
      await fsp.rm(planFile,{force:true});
      single=true;await makeParts(true);report();await transfer(parts[0],signal);
    }
    clearInterval(timer);timer=null;pauseCheck(signal);received=a.bytes;report('verifying','正在校验 SHA-256…');
    const assembled=path.join(cache,'verified.part');
    if(await exists(assembled)) {await partSize(assembled,a.bytes);await fsp.rm(assembled);}
    const output=await fsp.open(assembled,'wx',0o600), hash=createHash('sha256');
    try {
      for(const p of parts)for await(const chunk of fs.createReadStream(p.file)) {
        pauseCheck(signal);hash.update(chunk);let offset=0;
        while(offset<chunk.length) {const {bytesWritten}=await output.write(chunk,offset,chunk.length-offset);if(!bytesWritten)throw downloadError('无法保存更新包，请检查磁盘空间和权限','DISK');offset+=bytesWritten;}
      }
    } finally {await output.close();}
    if(hash.digest('hex')!==sha) {
      for(const p of parts)await fsp.rm(p.file,{force:true});await fsp.rm(planFile,{force:true});await fsp.rm(assembled,{force:true});received=0;
      throw downloadError('SHA-256 校验失败，已清除损坏缓存，请重新下载','HASH');
    }
    pauseCheck(signal);
    // Hard-link promotion is atomic and exclusive; copy exclusively on filesystems without links.
    for(;;) {
      try {await fsp.link(assembled,archive);break;}
      catch(e) {
        if(e.code==='EEXIST') {const ext=path.extname(a.name);archive=path.join(job.cache,path.basename(a.name,ext)+'-'+(number++)+ext);continue;}
        if(!['EPERM','EOPNOTSUPP','ENOTSUP','EXDEV'].includes(e.code))throw e;
        try {await fsp.copyFile(assembled,archive,fs.constants.COPYFILE_EXCL);break;}catch(copy){if(copy.code!=='EEXIST')throw copy;}
      }
    }
    complete=true;
    status('ready','SHA-256 校验通过，可以安装新版本。',1,{archive,sha256:sha,name:a.name,version:job.version,received:a.bytes,total:a.bytes,speed:0,...(network.route?{route:network.route}:{})});
  } catch(e) {
    clearInterval(timer);timer=null;
    if(signal?.aborted)e=downloadError('下载已暂停，进度已保存','PAUSED');
    const message=e.code==='PAUSED'?e.message:e.code==='HASH'?e.message:['ENOSPC','EACCES','EPERM'].includes(e.code)?'无法保存更新包，请检查磁盘空间和权限':e.retryable||['ECONNRESET','ETIMEDOUT','ERR_STREAM_PREMATURE_CLOSE','EAI_AGAIN','ENOTFOUND'].includes(e.code)?'网络连接中断，进度已保存，点击继续下载':e.message;
    e.downloadState={message,progress:progress(),received,total:a.bytes,speed:0,eta:-1,resumable:received>0,retries,code:e.code || 'NETWORK',...(network.route?{route:network.route}:{}),...(e.routes?{routes:e.routes}:{})};throw e;
  } finally {
    clearInterval(timer);
    try {if((await readJSON(lockFile)).token===lockToken)await fsp.rm(lockFile);}catch{}
    if(complete)await fsp.rm(cache,{recursive:true,force:true});
  }
  } finally {
    directHttpAgent?.destroy();
    directHttpsAgent?.destroy();
  }
}

// Never extract through an archive-created symlink, including directory links.
export function safeName(name) {
  name = name.replaceAll('\\', '/').replace(/\/$/, '');
  if (!name || name.startsWith('/') || name.includes(':') || /[\x00-\x1f]/.test(name) || name.split('/').some(p => !p || p === '..' || p === '.' || /[. ]$/.test(p) || /^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$)/i.test(p))) throw Error('更新包包含不安全路径：' + name);
  return name;
}
async function parentDirs(root, name) {
  let current = root;
  for (const part of name.split('/').slice(0, -1)) {
    current = path.join(current, part);
    if (await exists(current)) {if (!(await fsp.lstat(current)).isDirectory()) throw Error('更新包路径穿过链接或文件');}
    else await fsp.mkdir(current);
  }
}
function linkTarget(name, target) {
  if (target.includes('\\') || target.includes(':') || path.posix.isAbsolute(target)) throw Error('更新包包含不安全链接');
  const normalized = path.posix.normalize(path.posix.join(path.posix.dirname(name), target));
  if (normalized === '..' || normalized.startsWith('../')) throw Error('更新包链接越界');
}
async function readAt(file, position, size) {
  const buffer = Buffer.alloc(size);
  const {bytesRead} = await file.read(buffer, 0, size, position);
  if (bytesRead !== size) throw Error('更新包被截断');
  return buffer;
}
async function saveEntry(root, entry, stream, expanded) {
  const name = safeName(entry.name);
  if (name.startsWith('__MACOSX/')) {for await (const _ of stream) {} return;}
  await parentDirs(root, name);
  const dest = path.join(root, name);
  if (entry.type === 'directory') {
    if (entry.size !== 0) throw Error('更新包目录条目无效');
    for await (const _ of stream) {}
    if (await exists(dest)) {if (!(await fsp.lstat(dest)).isDirectory()) throw Error('更新包目录冲突');}
    else await fsp.mkdir(dest);
    return;
  }
  if (await exists(dest)) throw Error('更新包包含重复路径');
  let bytes = 0, crc = 0;
  const measure = new Transform({transform(chunk, _, cb) {
    bytes += chunk.length; expanded.value += chunk.length; crc = crc32(chunk, crc);
    if (bytes > entry.size || expanded.value > (expanded.limit ?? MAX_EXPANDED)) return cb(Error('更新包解压大小超过限制'));
    cb(null, chunk);
  }});
  if (entry.type === 'symlink') {
    let target = entry.target;
    if (target === undefined) {
      let raw = '';
      for await (const chunk of stream) {
        bytes += chunk.length; expanded.value += chunk.length; crc = crc32(chunk,crc); raw += chunk;
        if (bytes > entry.size || bytes > 4096 || expanded.value > (expanded.limit ?? MAX_EXPANDED)) throw Error('更新包链接过长');
      }
      target = raw;
    } else if (entry.size !== 0) throw Error('更新包链接条目无效');
    linkTarget(name, target); await fsp.symlink(target, dest);
  } else {
    await pipeline(stream, measure, fs.createWriteStream(dest, {flags:'wx',mode:(entry.mode & 0o777) || 0o644}));
  }
  if (entry.type !== 'symlink' || entry.target === undefined) {
    if (bytes !== entry.size || (entry.crc !== undefined && crc !== entry.crc)) throw Error('更新包文件校验失败');
  }
}

async function extractZip(archive, root, limits = {}) {
  const file = await fsp.open(archive); const expanded = {value:0, limit:limits.maxBytes};
  try {
    const size = (await file.stat()).size, tail = await readAt(file, Math.max(0,size-65557), Math.min(size,65557));
    let end = -1;
    for (let p = tail.length - 22; p >= 0; p--) if (tail.readUInt32LE(p) === 0x06054b50 && p + 22 + tail.readUInt16LE(p+20) === tail.length) {end = p; break;}
    if (end < 0 || tail.readUInt16LE(end+4) || tail.readUInt16LE(end+6)) throw Error('ZIP 格式无效');
    const count = tail.readUInt16LE(end+10); let offset = tail.readUInt32LE(end+16);
    if (count > (limits.maxEntries ?? 65534) || count === 65535 || offset === 0xffffffff) throw Error('不支持 ZIP64 更新包');
    for (let i = 0; i < count; i++) {
      const h = await readAt(file,offset,46);
      if (h.readUInt32LE(0) !== 0x02014b50 || h.readUInt16LE(8) & 1) throw Error('ZIP 目录无效或已加密');
      const length = h.readUInt16LE(28), name = (await readAt(file,offset+46,length)).toString('utf8');
      const mode = h.readUInt32LE(38) >>> 16, method = h.readUInt16LE(10), packed = h.readUInt32LE(20), unpacked = h.readUInt32LE(24);
      const local = h.readUInt32LE(42), header = await readAt(file,local,30);
      if (header.readUInt32LE(0) !== 0x04034b50 || ![0,8].includes(method) || unpacked === 0xffffffff) throw Error('ZIP 文件格式不支持');
      const start = local + 30 + header.readUInt16LE(26) + header.readUInt16LE(28);
      if (start + packed > size) throw Error('ZIP 文件越界');
      const source = packed ? fs.createReadStream(archive,{start,end:start+packed-1}) : Readable.from([]);
      const stream = method === 8 ? source.pipe(createInflateRaw()) : source;
      source.on('error', error => stream.destroy(error));
      await saveEntry(root,{name,size:unpacked,mode,crc:h.readUInt32LE(16),type:name.endsWith('/')?'directory':(mode & 0o170000) === 0o120000?'symlink':'file'},stream,expanded);
      status('extracting', '正在展开新版本…', 0.15 + 0.65 * (i+1)/count);
      offset += 46 + length + h.readUInt16LE(30) + h.readUInt16LE(32);
    }
  } finally {await file.close();}
}

export async function extractPackageArchive(archive, root) {
  const info=await fsp.stat(archive);
  if(!info.isFile() || info.size>256*1024**2) throw Error("插件归档超过 256 MiB 限制");
  await fsp.mkdir(root,{recursive:true});
  const limits={maxBytes:1024**3,maxEntries:20000};
  if(/\.zip$/i.test(archive)) await extractZip(archive,root,limits);
  else if(/\.(tgz|tar\.gz)$/i.test(archive)) await extractTar(archive,root,limits);
  else throw Error("仅支持 ZIP、TGZ 或 TAR.GZ 插件包");
}

function tarText(buffer) {return buffer.toString('utf8').split('\0')[0];}
function tarNumber(buffer) {const n = parseInt(tarText(buffer).trim() || '0',8); if (!Number.isSafeInteger(n) || n < 0) throw Error('TAR 数值无效'); return n;}
async function extractTar(archive, root, limits = {}) {
  const tar = path.join(root, '.archive.tar'); let inflated = 0;
  await pipeline(fs.createReadStream(archive), createGunzip(), new Transform({transform(c,_,cb) {inflated += c.length; cb(inflated > (limits.maxBytes ?? MAX_EXPANDED) ? Error('更新包过大') : null,c);}}),fs.createWriteStream(tar,{flags:'wx',mode:0o600}));
  const file = await fsp.open(tar); let offset = 0, pax = {}, global = {}, longName, longLink; const expanded = {value:0, limit:limits.maxBytes}; let entries=0;
  try {
    while (offset + 512 <= inflated) {
      if (++entries > (limits.maxEntries ?? 1000000)) throw Error("归档条目过多");
      const h = await readAt(file,offset,512); if (h.every(b => b === 0)) break;
      const sum = h.reduce((a,b,i) => a + (i >= 148 && i < 156 ? 32 : b),0);
      if (sum !== tarNumber(h.subarray(148,156))) throw Error('TAR 头校验失败');
      const size = tarNumber(h.subarray(124,136)), type = String.fromCharCode(h[156]), start = offset + 512;
      if (start + size > inflated) throw Error('TAR 文件被截断');
      let name = tarText(h.subarray(0,100)), prefix = tarText(h.subarray(345,500)); if (prefix) name = prefix + '/' + name;
      if (['x','g','L','K'].includes(type)) {
        if (size > 1024*1024) throw Error('TAR 扩展信息过大');
        const raw = await readAt(file,start,size);
        if (type === 'L') longName = tarText(raw).replace(/\n$/,'');
        else if (type === 'K') longLink = tarText(raw).replace(/\n$/,'');
        else {
          const values = {}; let p = 0;
          while (p < raw.length) {const space = raw.indexOf(32,p), n = Number(raw.subarray(p,space).toString()); if (space < p || !Number.isSafeInteger(n) || n <= 0 || p+n > raw.length) throw Error('PAX 格式无效'); const line = raw.subarray(space+1,p+n-1).toString(), eq = line.indexOf('='); values[line.slice(0,eq)] = line.slice(eq+1); p += n;}
          if (type === 'g') global = {...global,...values}; else pax = values;
        }
      } else {
        const attrs = {...global,...pax}; name = attrs.path || longName || name;
        const target = attrs.linkpath || longLink || tarText(h.subarray(157,257));
        if (!['0','\0','5','2'].includes(type)) throw Error('更新包含不支持的 TAR 条目');
        const stream = size ? fs.createReadStream(tar,{start,end:start+size-1}) : Readable.from([]);
        await saveEntry(root,{name,size,mode:tarNumber(h.subarray(100,108)),type:type==='5'?'directory':type==='2'?'symlink':'file',target},stream,expanded);
        pax = {}; longName = longLink = undefined;
        status('extracting', '正在展开新版本…', 0.15 + 0.65 * start/inflated);
      }
      offset = start + Math.ceil(size/512)*512;
    }
  } finally {await file.close(); await fsp.rm(tar,{force:true});}
}

function insideDirectory(root, file) {
  const relative = path.relative(root, file);
  return relative !== '' && !path.isAbsolute(relative) && relative !== '..' && !relative.startsWith('..' + path.sep);
}
// Keep the frozen Python/Qt libraries, platform plugins and QML imports.
// The standalone window needs only its QML, icons and the two Node modules.
function installerFile(source, resources) {
  const relative = path.relative(resources,source).split(path.sep).join('/');
  if (relative === 'plugins' || relative === 'plugins/platforms' || relative.startsWith('plugins/platforms/')) return true;
  if (/^(?:resources|plugins|characters|sandbox|umeko-plugins|plugin-runtime|desktop-plugin-resources|provider-resources|bundled-skills|cowork-skills|local-capabilities|webview-support)(?:\/|$)/i.test(relative)) return false;
  if (/^(?:.*\/)?(?:node_modules|Qt6?Web(?:Engine|View)[^/]*)$/i.test(relative)) return false;
  if (relative.startsWith('runtime/'))
    return ['runtime/node','runtime/node/node.exe','runtime/update-engine.mjs','runtime/update-cleanup.mjs'].includes(relative);
  if (relative.startsWith('app/'))
    return ['app/icons','app/qml','app/qml/Installer.qml','app/qml/english.js'].includes(relative) || relative.startsWith('app/icons/');
  return true;
}

async function runtimeFiles(job, install, executable) {
  const resources = path.join(install, job.resourceRelative);
  if (resources !== install && !insideDirectory(install, resources)) throw Error('安装任务无效');
  const files = [path.relative(install, executable), path.join(job.resourceRelative,'build-info.json')];
  const packaged = process.platform === 'win32' && job.resourceRelative === '_internal';
  if (packaged)
    files.push(...['node/node.exe','update-engine.mjs','update-cleanup.mjs'].map(name=>path.join(job.resourceRelative,'runtime',name)));
  const qml = path.join(job.resourceRelative, 'app/qml/Installer.qml');
  if (packaged || await exists(path.join(install, qml))) files.push(qml);
  // Discover once from the source. Missing files in the copy must not shrink the list.
  for (const dir of ['', 'PySide6', 'PySide6/Qt/bin', 'PySide6/plugins/platforms',
                     'PySide6/Qt/plugins/platforms', 'plugins/platforms', 'platforms']) {
    const directory = await fsp.realpath(path.join(resources, dir)).catch(error => {
      if (error.code === 'ENOENT') return null;
      throw error;
    });
    if (!directory) continue;
    if (directory !== install && !insideDirectory(install, directory)) throw Error('安装任务无效');
    const names = await fsp.readdir(directory);
    for (const name of names.sort()) {
      if (/^(?:python\d*\.dll|libpython.*|Qt6(Core|Gui|Quick|Qml)\.dll|libQt6(Core|Gui|Quick|Qml)\.so.*|qwindows\.dll|libq(cocoa|xcb)\..*)$/i.test(name))
        files.push(path.join(job.resourceRelative, dir, name));
    }
  }
  return files;
}

async function runtimeIdentity(job, install, files, root) {
  const stamps = await Promise.all(files.map(async name=>{
    const target = await fsp.realpath(path.join(root,name));
    if (!insideDirectory(root,target)) throw Error('安装任务无效');
    const stat = await fsp.stat(target);
    if (!stat.isFile()) throw Error('安装任务无效');
    return [name,stat.size,stat.mtimeMs,stat.ino];
  }));
  return JSON.stringify([install,job.version,job.sha256,job.archive,stamps]);
}

// Enumerate the filtered copy, never following directory links. Bundle links
// (notably macOS frameworks) must resolve inside the helper and stay unchanged.
async function runtimeManifest(root) {
  const entries = new Map();
  async function visit(directory) {
    const children = await fsp.readdir(directory, {withFileTypes:true});
    const files = [];
    for (const child of children) {
      const file = path.join(directory,child.name);
      const name = path.relative(root,file);
      if (child.isSymbolicLink()) {
        if (!insideDirectory(root,await fsp.realpath(file))) throw Error('安装任务无效');
        entries.set(name,await fsp.readlink(file));
      } else if (child.isDirectory()) {
        await visit(file);
      } else if (child.isFile()) {
        files.push(name);
      } else throw Error('安装任务无效');
    }
    // Bound outstanding metadata requests even for large Qt/Python bundles.
    for (let i = 0; i < files.length; i += 64) {
      await Promise.all(files.slice(i,i+64).map(async name=>{
        const stat = await fsp.lstat(path.join(root,name));
        if (!stat.isFile()) throw Error('安装任务无效');
        entries.set(name,stat.size);
      }));
    }
  }
  await visit(root);
  return entries;
}

async function matchesRuntimeManifest(root, saved) {
  if (!Array.isArray(saved) || !saved.length) return false;
  const current = await runtimeManifest(root);
  // The preflight may create additional files after staging.
  return saved.every(([name,value])=>current.has(name) && current.get(name) === value);
}

export async function prepare(job, jobFile) {
  const install = await fsp.realpath(job.installDir), executable = await fsp.realpath(job.executable);
  if (job.profileDir) {
    const profile=await fsp.realpath(job.profileDir).catch(error=>{if(error.code==='ENOENT')return path.resolve(job.profileDir);throw error;});
    if(profile===install || insideDirectory(install,profile))throw Error('用户数据位于安装目录内，不能自动替换程序');
  }
  if (!insideDirectory(install,executable) || !await exists(path.join(install,job.resourceRelative,'build-info.json'))) throw Error('仅打包版支持安装更新；源码版本请使用 Git 更新');
  if (path.dirname(install) === install || !/^[a-f0-9]{64}$/.test(job.sha256 || '')) throw Error('安装任务无效');
  // Copy the running app and libraries out of the destination before Windows locks them.
  const helper = path.join(await fsp.realpath(path.dirname(jobFile)),'installer-runtime' + (process.platform === 'darwin' ? '.app' : ''));
  if (insideDirectory(install,helper)) throw Error('更新缓存目录不能位于安装目录内');
  // A ready button must never queue behind another update for 25 seconds.
  const wait = job.silentPrestage === true ? 25000 : 0;
  const {held} = await acquireUpdateLock(updateLockPath(install),'prepare',{wait});
  if (!held) throw Error(updateLockBusyMessage(job.language));
  try {
    status('preparing','正在准备独立安装器…');
    await fsp.access(path.dirname(install),fs.constants.W_OK);
    const files = await runtimeFiles(job, install, executable);
    const source = await runtimeIdentity(job,install,files,install);
    const receipt = jobFile+'.prepared';
    if (await exists(helper)) {
      const saved = await readJSON(receipt).catch(()=>null);
      if (!saved || saved.source !== source || (await fsp.lstat(helper)).isSymbolicLink())
        throw Error('安装任务已存在，请重新下载');
      const current = await runtimeIdentity(job,install,files,helper).catch(()=>null);
      if (!current || saved.runtime !== current || !await matchesRuntimeManifest(helper,saved.manifest).catch(()=>false))
        await fsp.rm(helper,{recursive:true,force:true});
    }
    if (!await exists(helper)) {
      const resources = path.join(install,job.resourceRelative);
      try {
        await fsp.cp(install,helper,{recursive:true,dereference:false,verbatimSymlinks:true,preserveTimestamps:true,
          filter:process.platform === 'win32' ? file=>installerFile(file,resources) : undefined});
        const archiveSize = (await fsp.stat(job.archive)).size;
        await writeJSON(receipt,{source,archiveSize,runtime:await runtimeIdentity(job,install,files,helper),
          manifest:Array.from(await runtimeManifest(helper))});
      } catch (error) {
        await fsp.rm(helper,{recursive:true,force:true}).catch(()=>{});
        throw error;
      }
    }
    const helperExe = path.join(helper,path.relative(install,executable));
    const autoLaunch = job.autoLaunch !== false;
    await writeJSON(jobFile,{...job,autoLaunch,installDir:install,executable,helperExe});
    status('prepared','独立安装器已准备就绪',1,{jobFile,helperExe,autoLaunch});
  } finally {await held.release();}

}

// The UI may already have committed. A missing parent is treated as exited.
// The worker keeps that same handle through waiting and directory replacement.
export async function windowsProcessGuard(job, jobFile) {
  const executable = job.helperExe || 'py';
  const args = job.helperExe ? ['--update-process-helper'] :
    ['-3', fileURLToPath(new URL('../app/update_windows.py', import.meta.url))];
  const child = spawn(executable, [...args, String(job.parentPid), job.installDir],
    {windowsHide:true, cwd:path.dirname(jobFile), stdio:['pipe','pipe','pipe'],
      env:{...process.env, PYTHONUTF8:'1', PYTHONIOENCODING:'utf-8'}});
  const closed = new Promise(resolve => child.once('close',resolve));
  let pending, stopped = false, timer, closing;
  const lines = createInterface({input:child.stdout});
  const failure = error => {
    stopped = true;
    if (pending) {const reject = pending.reject; pending = undefined; clearTimeout(timer); reject(error);}
  };
  child.on('error', failure);
  child.stdin.on('error', failure);
  // Native diagnostics go through the structured protocol, never raw paths.
  child.stderr.resume();
  child.on('exit', () => failure(Error('Windows process helper stopped unexpectedly')));
  lines.on('line', line => {
    try {
      const value = JSON.parse(line);
      if (value.state === 'error') {failure(Error(value.message)); return;}
      if (pending) {const resolve = pending.resolve; pending = undefined; clearTimeout(timer); resolve(value);}
    } catch (error) {failure(error);}
  });
  const response = timeout => new Promise((resolve,reject) => {
    if (stopped) {reject(Error('Windows process helper is unavailable')); return;}
    pending = {resolve,reject};
    timer = setTimeout(() => failure(Error('Windows process helper did not respond')), timeout);
  });
  const request = (command, timeout = 30000, extra = {}) => {
    const result = response(timeout + 1000);
    child.stdin.write(JSON.stringify({command,timeout,...extra})+'\n', 'utf8');
    return result;
  };
  const close = () => closing ??= (async () => {
    clearTimeout(timer); lines.close(); child.stdin.end();
    if (child.pid && child.exitCode === null && child.signalCode === null) child.kill();
    await closed;
  })();
  try {
    if ((await response(30000)).state !== 'ready') throw Error('Windows process helper was not ready');
  } catch (error) {await close(); throw error;}
  return {
    async wait(timeout) {
      const deadline = Date.now() + timeout;
      let result;
      do {
        result = await request('wait', Math.min(75, Math.max(0, deadline-Date.now())));
        if (result.state !== 'timeout') break;
        if (await exists(jobFile+'.cancel')) throw Error('安装已取消，未修改现有版本。');
      } while (Date.now() < deadline);
      if (!['exited','timeout'].includes(result.state)) throw Error('Invalid Windows process wait result');
      return result.state === 'exited';
    },
    async stopUmekoProcesses(managedProcesses = []) {
      const result = await request('stop-umeko', 4000, {
        installerPid: job.installerPid, profileDir: job.profileDir, managedProcesses,
        matchNames: job.matchUmekoNames !== false,
        excludePids: [process.pid, child.pid],
        excludeDirs: [job.cache, path.join(path.dirname(jobFile),'installer-runtime')].filter(Boolean),
      });
      if (result.state !== 'cleaned') throw Error('Invalid Windows cleanup result');
      return result.exited;
    },
    async blockers() {
      const result = await request('blockers');
      if (result.state !== 'blockers' || !Array.isArray(result.names)) throw Error('Invalid Windows process query result');
      return [...new Set(result.names.filter(name => typeof name === 'string').map(name => path.win32.basename(name)))];
    },
    async stopBlockers({elevate = true, timeout = 65000} = {}) {
      const result = await request('stop_blockers', timeout, {elevate: Boolean(elevate)});
      if (result.state !== 'stopped') throw Error('Invalid Windows process stop result');
      const normalize = list => [...new Set((Array.isArray(list) ? list : []).filter(name => typeof name === 'string').map(name => path.win32.basename(name)))];
      return {
        stopped: normalize(result.stopped),
        denied: normalize(result.denied),
        failed: normalize(result.failed),
        remaining: normalize(result.remaining),
        accessDenied: Boolean(result.accessDenied),
        elevated: Boolean(result.elevated),
        cancelled: Boolean(result.cancelled),
        error: typeof result.error === 'string' ? result.error : '',
      };
    },
    close,
  };
}

export async function renameRetry(source, target, {guard, language, onBlocked} = {}) {
  for (let attempt = 0; ; attempt++) {
    try {await fsp.rename(source,target); return;}
    catch (error) {
      if (!['EPERM','EACCES','EBUSY'].includes(error.code)) throw error;
      if (attempt < 30) {
        await sleep(200);
        continue;
      }
      if (guard || onBlocked) {
        const names = guard ? await guard.blockers().catch(() => []) : [];
        error.blockers = names;
        error.message = language === 'en' ? (names.length ?
          `The installation folder is being used by: ${names.join(', ')}. Close them and try again.` :
          'The installation folder is being used by another program. Close it and try again.') : (names.length ?
          `安装目录正被这些程序使用：${names.join('、')}。请关闭它们后重试。` :
          '安装目录正被其他程序使用，请关闭占用程序后重试。');
      }
      if (!await onBlocked?.(error, {guard, language})) throw error;
      attempt = -1;
    }
  }
}
export async function waitForInstallRetry(error, {guard, language} = {}) {
  const canStopBlockers = Boolean(guard && typeof guard.stopBlockers === 'function');
  const english = language === 'en';
  const emitBlocked = (message, blockers = error.blockers || []) =>
    status('blocked', message, -1, {canStopBlockers, blockers});
  const input = createInterface({input:process.stdin});
  try {
    emitBlocked(error.message);
    for await (const rawLine of input) {
      const line = rawLine.trim();
      if (line === 'retry') {
        status('installing', english ? 'Installing update…' : '正在安装新版本…', 0.9);
        return true;
      }
      if (line === 'stop-blockers' && canStopBlockers) {
        status('stopping', english ? 'Stopping programs using the installation folder…' : '正在停止占用安装目录的程序…', -1);
        let result;
        try {
          result = await guard.stopBlockers({elevate: true});
        } catch (stopError) {
          emitBlocked(english
            ? `Could not stop those programs (${stopError.message}). Close them manually and try again.`
            : `未能停止占用程序（${stopError.message}）。请手动关闭后重试。`);
          continue;
        }
        if (result.error) {
          emitBlocked(english
            ? `Could not stop those programs (${result.error}). Close them manually and try again.`
            : `未能停止占用程序（${result.error}）。请手动关闭后重试。`, result.remaining);
          continue;
        }
        if (result.cancelled) {
          const names = result.remaining.length ? result.remaining : (error.blockers || []);
          emitBlocked(english
            ? (names.length ? `Administrator permission was cancelled. Close ${names.join(', ')} manually and try again.`
                            : 'Administrator permission was cancelled. Close the programs manually and try again.')
            : (names.length ? `已取消管理员授权。请手动关闭 ${names.join('、')} 后重试，或再次点击「停止这些程序」。`
                            : '已取消管理员授权。请手动关闭占用程序后重试，或再次点击「停止这些程序」。'), names);
          continue;
        }
        if (result.remaining.length) {
          emitBlocked(english
            ? `Still unable to stop: ${result.remaining.join(', ')}. Close them manually and try again.`
            : `仍无法停止这些程序：${result.remaining.join('、')}。请手动关闭它们后重试。`, result.remaining);
          continue;
        }
        status('installing', english ? 'Installing update…' : '正在安装新版本…', 0.9);
        return true;
      }
    }
    return false;
  } finally {
    input.close();
  }
}

export function verifyMacAppSignature(payload, language, run = spawnSync) {
  // A cold, deep verification of the unpacked app can take longer on Intel.
  const signature = run('/usr/bin/codesign', ['--verify', '--deep', '--strict', payload],
    {timeout:180000, encoding:'utf8'});
  if (!signature.error && signature.status === 0) return;
  const reason = signature.error?.code || signature.signal || signature.status;
  const detail = (signature.stderr || '').replaceAll(payload, 'Umeko.app').slice(0, 1500).trim();
  console.error('codesign verification failed:', reason, detail);
  if (signature.error?.code === 'ETIMEDOUT') {
    throw Error(language === 'en' ? 'Signature verification timed out. The installed version was kept.'
      : 'macOS 应用签名校验超时，已保留当前版本。');
  }
  throw Error(language === 'en' ? 'Signature verification failed. The installed version was kept.'
    : '解包后的 macOS 应用签名校验失败，已保留当前版本。');
}

const validPid = pid => Number.isSafeInteger(pid) && pid > 1 && pid <= 0x7fffffff;
function canonicalPosix(file) {
  if (typeof file !== 'string' || !path.posix.isAbsolute(file)) return '';
  try {
    return fs.realpathSync.native(file);
  } catch {
    return path.posix.resolve(file);
  }
}

function safePosixRoot(root) {
  return path.posix.isAbsolute(root) && !['/', '/usr', '/usr/local', '/opt', '/Applications', '/tmp', '/private/tmp', '/home', '/Users'].includes(root)
    && !/^\/(?:System|Library|etc|dev|proc|sys|bin|sbin|usr\/(?:local\/)?(?:bin|sbin|lib))(\/|$)/.test(root);
}

const scriptHost = /^(?:node(?:js)?|pythonw?[\d.]*|pyw?|javaw?|pwsh|powershell(?:_ise)?|cmd|bash|sh|dash|zsh|ksh|fish|cscript|wscript|perl|ruby|php|lua|dotnet|deno|bun)(?:\.exe)?$/i;
const umekoImage = /^umeko(?:-command-host|-transcript-worker|-local-capabilities|-cua)?$/i;
const externalImage = /^(?:(?:google )?chrome|chromium|msedge|microsoft edge|firefox|brave(?: browser)?|opera|safari|explorer|finder|code|visual studio code|notepad|winword|excel|powerpnt|wps|open|xdg-open|gio)(?:\.exe)?$/i;

function linuxProcess(pid, inaccessible) {
  const base = '/proc/'+pid;
  const stat = fs.readFileSync(base+'/stat','utf8');
  const fields = stat.slice(stat.lastIndexOf(')')+2).split(' ');
  if (fields[0] === 'Z') return;
  if (!fields[19]) throw Error('Invalid process start time');
  const image = canonicalPosix(fs.readlinkSync(base+'/exe'));
  const row = {pid, ppid:Number(fields[1]), start:fields[19], image};
  // Only a direct script argument can establish ownership, never arbitrary arguments.
  if (inaccessible && scriptHost.test(path.posix.basename(image))) {
    try {
      row.script = fs.readFileSync(base+'/cmdline','utf8').split('\0')[1];
    } catch (error) {
      if (!['EACCES','EPERM'].includes(error.code)) throw error;
      inaccessible.add(pid);
    }
  }
  return row;
}

function macScriptOperand(image, command) {
  const name = path.posix.basename(image);
  if (!scriptHost.test(name)) return;
  // comm gives us the executable boundary even when the bundle name contains spaces.
  const first = command.match(/^\S+/)?.[0];
  const executable = [image, '"'+image+'"', "'"+image+"'", name, '"'+name+'"', "'"+name+"'"]
    .find(value => command.startsWith(value) && /\s/.test(command[value.length] || ''))
    || (first && path.posix.basename(first) === name && first);
  if (!executable) return;
  let rest = command.slice(executable.length).trimStart();
  // Skip only standalone switches. Eval, module and option values are not scripts.
  while (rest.startsWith('-')) {
    const flag = rest.match(/^\S+/)[0];
    rest = rest.slice(flag.length).trimStart();
    if (flag === '--') break;
    if (/^node(?:js)?$/.test(name) &&
        /^--(?:experimental-(?:modules|vm-modules|strip-types|transform-types|require-module|wasm-modules)|no-warnings|enable-source-maps|trace-warnings)$/.test(flag)) continue;
    if (/^pythonw?[\d.]*$/.test(name) && /^-[uBIOEsS]+$/.test(flag)) continue;
    return;
  }
  const quoted = rest.match(/^(["'])(\/.*?)\1(?:\s|$)/);
  if (quoted) rest = quoted[2];
  if (!rest.startsWith('/')) return;
  // ps flattens argv. Grow only the first operand and stop even for an external file.
  for (const boundary of rest.matchAll(/\s+|$/g)) {
    if (quoted && boundary.index !== rest.length) continue;
    const candidate = rest.slice(0,boundary.index);
    try {
      if (fs.statSync(candidate,{throwIfNoEntry:false})?.isFile()) return candidate;
    } catch {
      // An unreadable operand cannot establish ownership. Keep scanning other PIDs.
      return;
    }
  }
}

export function psProcesses(pid, run = spawnSync, diagnostics = {}, platform = process.platform) {
  const args = pid ? ['-ww','-p',String(pid)] : ['-axww'];
  const result = run('/bin/ps', [...args,'-o','pid=,ppid=,lstart=,comm='],
    {encoding:'utf8', timeout:1500, maxBuffer:8*1024*1024, env:{...process.env, LC_ALL:'C'}});
  if (result.error) throw result.error;
  if (pid && result.status === 1 && !result.stdout && !result.stderr && !result.signal) return [];
  if (result.signal || result.status !== 0) throw Error('ps exited with '+(result.signal || result.status));
  const rows = [];
  for (const line of result.stdout.split('\n')) {
    const match = line.match(/^\s*(\d+)\s+(\d+)\s+(\S+\s+\S+\s+\d+\s+\S+\s+\d+)\s+(.+)$/);
    if (!match) continue;
    rows.push({pid:Number(match[1]), ppid:Number(match[2]), start:match[3], image:match[4]});
  }
  if (!rows.length) throw Error('No readable ps records');
  if (!pid && platform === 'darwin') {
    // Keep comm separate: executable paths can contain spaces. Join on PID and start.
    let commands;
    try {
      commands = run('/bin/ps',['-axww','-o','pid=,lstart=,args='],
        {encoding:'utf8',timeout:1500,maxBuffer:8*1024*1024,env:{...process.env,LC_ALL:'C'}});
    } catch (error) {
      commands = {error};
    }
    if (commands.error || commands.signal || commands.status !== 0) {
      // Retain comm identities but never log argv, stderr or raw spawn messages.
      diagnostics.discoveryIncomplete = true;
      const reason = commands.error ? (commands.error.code || 'spawn error')
        : commands.signal || 'exit '+commands.status;
      diagnostics.discoveryError = 'ps args: '+reason;
    } else {
      const byPid = new Map(rows.map(row => [row.pid,row]));
      for (const line of commands.stdout.split('\n')) {
        const match = line.match(/^\s*(\d+)\s+(.{24})\s+(.+)$/);
        const row = match && byPid.get(Number(match[1]));
        if (row && row.start === match[2]) {
          const script = macScriptOperand(row.image,match[3]);
          if (script) row.script = script;
        }
      }
    }
  }
  return rows;
}

function posixProcesses(inaccessible, diagnostics) {
  return process.platform === 'linux' ? linuxProcesses(inaccessible) : psProcesses(undefined,spawnSync,diagnostics);
}

export function linuxProcesses(inaccessible) {
  const rows = [];
  for (const entry of fs.readdirSync('/proc')) {
    if (!/^\d+$/.test(entry)) continue;
    try {
      const row = linuxProcess(Number(entry), inaccessible);
      if (row) rows.push(row);
    } catch (error) {
      if (['EACCES','EPERM'].includes(error.code)) inaccessible.add(Number(entry));
      if (!['ENOENT','ESRCH','EACCES','EPERM'].includes(error.code)) throw error;
    }
  }
  if (!rows.length && !inaccessible.size) throw Error('No readable procfs records');
  return rows;
}

function readIdentity(pid) {
  try {
    if (process.platform === 'linux') return linuxProcess(pid);
    const row = psProcesses(pid)[0];
    return row && normalizedIdentity(row);
  } catch (error) {
    if (!['ENOENT','ESRCH'].includes(error.code)) throw error;
  }
}

function normalizedIdentity(row) {
  return {...row, image:canonicalPosix(row.image) || row.image};
}

function sameProcess(row, current) {
  return current && row.pid === current.pid && row.start && row.start === current.start
    && row.image && (canonicalPosix(row.image) || row.image) === (canonicalPosix(current.image) || current.image);
}

export function posixCleanupTargets(job, rows, parent) {
  const install = canonicalPosix(job.installDir);
  if (!safePosixRoot(install)) return [];
  const roots = [install];
  const profile = canonicalPosix(job.profileDir);
  if (safePosixRoot(profile)) {
    for (const sub of ['local-capabilities','desktop-plugins','provider-plugins']) {
      const dir = canonicalPosix(path.posix.join(profile,sub));
      if (safePosixRoot(dir)) roots.push(dir);
    }
  }
  const under = (dir,file) => file?.startsWith(dir+'/');
  const protectedDirs = [job.cache,job.runtimeDir,...(job.excludeDirs || [])].map(canonicalPosix).filter(Boolean);
  const runtime = new Set([process.pid,job.installerPid].filter(validPid));
  const excluded = new Set(runtime);
  const parents = new Map(rows.map(row => [row.pid,row.ppid]));
  for (const pid of excluded) {
    const ancestor = parents.get(pid);
    if (validPid(ancestor)) excluded.add(ancestor);
  }
  const children = new Map(), selected = new Set();
  const owners = new Map(), bundledHosts = new Map();
  const registered = new Map((job.managedProcesses || []).map(row => [row.pid,normalizedIdentity(row)]));
  const normalized = rows.map(normalizedIdentity);
  if (parent) parent = normalizedIdentity(parent);
  for (const row of normalized) {
    const {pid,ppid,image} = row;
    if (!validPid(pid)) continue;
    if (!children.has(ppid)) children.set(ppid,[]);
    children.get(ppid).push(pid);
    const name = path.posix.basename(image || '');
    const host = scriptHost.test(name);
    const script = host ? canonicalPosix(row.script) : '';
    const matches = dir => under(dir,image) || under(dir,script);
    if (sameProcess(row,job.protectedProcesses?.get(pid)) || externalImage.test(name) || protectedDirs.some(matches)) {
      runtime.add(pid);
      continue;
    }
    if (pid === job.parentPid) {
      if (sameProcess(row,parent) && (!excluded.has(pid) || parents.get(job.installerPid) === pid))
        selected.add(pid);
      else runtime.add(pid);
    } else if (!excluded.has(pid)) {
      const managed = sameProcess(row,registered.get(pid));
      if (host && roots.some(dir => under(dir,image))) bundledHosts.set(pid,row);
      const bundled = roots.some(dir => under(dir,host ? script : image));
      const dedicated = job.matchUmekoNames !== false && umekoImage.test(name);
      if (managed || bundled || dedicated) selected.add(pid);
    }
    if (selected.has(pid) && row.start && (pid === job.parentPid || umekoImage.test(name)))
      owners.set(pid,row);
  }
  // A registered service alone cannot claim its children. Only follow bundled
  // interpreters from a verified Umeko instance, rejecting recycled parent PIDs.
  for (const [pid,owner] of owners) {
    for (const child of children.get(pid) || []) {
      const row = bundledHosts.get(child);
      if (!row?.start) continue;
      const ordered = /^\d+$/.test(owner.start) && /^\d+$/.test(row.start)
        ? BigInt(owner.start) <= BigInt(row.start) : Date.parse(owner.start) <= Date.parse(row.start);
      if (ordered) {
        selected.add(child);
        owners.set(child,row);
      }
    }
  }
  // Protect unrelated branches, including their descendants.
  for (const pid of selected) {
    for (const child of children.get(pid) || []) {
      if (!selected.has(child)) runtime.add(child);
    }
  }
  for (const pid of runtime) for (const child of children.get(pid) || []) runtime.add(child);
  if (job.protectedProcesses) for (const row of normalized) {
    if (runtime.has(row.pid) && row.start && row.image && row.pid !== job.parentPid)
      job.protectedProcesses.set(row.pid,row);
  }
  return normalized.filter(row => selected.has(row.pid) && !runtime.has(row.pid));
}

function alive(pid) {
  if (!validPid(pid)) return false;
  try {process.kill(pid,0); return true;} catch (error) {return error.code === 'EPERM';}
}

export async function stopPosix(job, parent, options) {
  const outcome = await cleanupPosix(job,parent,options);
  if (outcome.discoveryFailed || outcome.discoveryIncomplete || outcome.remaining.length)
    console.error('Incomplete background process cleanup:', JSON.stringify(outcome));
  return outcome;
}

async function cleanupPosix(job, parent, {
  discover = posixProcesses, identity = readIdentity, signal = process.kill, isAlive = alive,
} = {}) {
  const outcome = {discoveryFailed:false, discoveryError:null, stopped:[], denied:[], failed:[], remaining:[]};
  let targets;
  try {
    const inaccessible = new Set();
    targets = posixCleanupTargets(job,discover(inaccessible,outcome),parent);
    if (inaccessible.size) {
      outcome.inaccessibleCount = inaccessible.size;
      outcome.discoveryIncomplete = true;
      outcome.denied.push(...inaccessible);
      const known = new Set([job.parentPid,...(job.managedProcesses || []).map(row => row.pid)]);
      const readable = new Set(targets.map(row => row.pid));
      for (const pid of inaccessible) {
        if (known.has(pid) && !readable.has(pid)) outcome.remaining.push(pid);
      }
    }
  } catch (error) {
    outcome.discoveryFailed = true;
    outcome.discoveryError = error.code || error.message;
    return outcome;
  }
  const pending = new Set(targets), signaled = new Set();
  function finish(row) {
    pending.delete(row);
    if (signaled.has(row)) outcome.stopped.push(row.pid);
  }
  function checkAndSignal(row, name) {
    try {
      if (!sameProcess(row,identity(row.pid))) return finish(row);
      if (name) {
        signal(row.pid,name);
        signaled.add(row);
      }
    } catch (error) {
      if (error.code === 'ESRCH') return finish(row);
      pending.delete(row);
      const denied = ['EPERM','EACCES'].includes(error.code);
      if (!denied || !outcome.denied.includes(row.pid)) outcome[denied ? 'denied' : 'failed'].push(row.pid);
      outcome.remaining.push(row.pid);
    }
  }
  for (const [name,timeout] of [['SIGTERM',1500],['SIGKILL',500]]) {
    for (const row of pending) checkAndSignal(row,name);
    const deadline = Date.now()+timeout;
    while (pending.size && Date.now()<deadline) {
      await sleep(50);
      for (const row of pending) if (!isAlive(row.pid)) finish(row);
    }
  }
  for (const row of pending) {
    checkAndSignal(row);
    if (pending.has(row)) outcome.remaining.push(row.pid);
  }
  return outcome;
}

export async function install(job, jobFile, options = {}) {
  const installDir = await fsp.realpath(job.installDir);
  const {held} = await acquireUpdateLock(updateLockPath(installDir),'install',{wait:options.lockWait ?? 0});
  if (!held) throw Error(updateLockBusyMessage(job.language));
  let guard;
  try {
    guard = options.guard || (process.platform === 'win32' ? await windowsProcessGuard({...job,installDir},jobFile) : undefined);
    await installWithGuard(job,jobFile,installDir,guard,options.onBlocked);
    // The interactive UI owns relaunch. Keep the destination reserved until
    // it starts the new app or closes without launching it.
    await options.onComplete?.();
  } finally {
    try {await guard?.close();}
    finally {await held.release();}
  }
}
async function installWithGuard(job, jobFile, installDir, guard, onBlocked) {
  // Commit is atomically published before parent shutdown. Never clear an
  // early commit on startup, and check cancellation again after the wait.
  const waitingMessage = '正在等待主程序与所有 agent 退出…';
  status('waiting',waitingMessage);
  const checkCancel = async () => {
    if (await exists(jobFile+'.cancel')) throw Error('安装已取消，未修改现有版本。');
  };
  let parent;
  if (!guard && alive(job.parentPid)) {
    try {parent = readIdentity(job.parentPid);}
    catch (error) {console.error('Cannot identify update parent:',error.code || error.message);}
  }
  const cleanupJob = {
    ...job,installDir,runtimeDir:path.join(path.dirname(jobFile),'installer-runtime'+(process.platform==='darwin'?'.app':'')),
    managedProcesses:[], protectedProcesses:new Map(),
  };
  // Capture service trees while their ancestry is still intact. No signals before commit.
  const snapshot = () => {
    try {
      const diagnostics = {};
      const rows = posixProcesses(new Set(),diagnostics);
      if (diagnostics.discoveryIncomplete) status('waiting',waitingMessage,-1,diagnostics);
      return rows;
    } catch (error) {
      console.error('Cannot snapshot update workers:',error.code || error.message);
      return [];
    }
  };
  const initial = !guard && parent ? snapshot() : [];
  const handoffDeadline = Date.now()+120000;
  while (!await exists(jobFile+'.commit')) {
    await checkCancel();
    if (Date.now() >= handoffDeadline || (guard ? await guard.wait(75) : !alive(job.parentPid))) {
      if (!await exists(jobFile+'.commit')) throw Error('主程序未确认安装交接，未修改现有版本。');
      break;
    }
    if (!guard) await sleep(75);
  }
  await checkCancel();
  const commit = JSON.parse(await fsp.readFile(jobFile+'.commit','utf8') || '{}');
  if (Array.isArray(commit.managedProcesses))
    cleanupJob.managedProcesses.push(...commit.managedProcesses.filter(row => validPid(row?.pid) && row.start && row.image));
  if (!guard) {
    // Classify both samples with the controller's registrations. The parent
    // may already have exited by the time we observe its commit marker.
    for (const rows of [initial,snapshot()]) {
      for (const {pid,start,image} of posixCleanupTargets(cleanupJob,rows,parent)) {
        // Only retain script hosts already proven owned by posixCleanupTargets.
        if (pid !== job.parentPid && start && image && scriptHost.test(path.posix.basename(image)))
          cleanupJob.managedProcesses.push({pid,start,image});
      }
    }
  }
  const grace = Number.isFinite(job.parentGraceMs) ? Math.max(0,Math.min(30000,Math.trunc(job.parentGraceMs))) : 8000;
  const deadline = Date.now()+grace;
  const parentError = job.language === 'en' ?
    'The previous version has not fully exited. Restart your computer before updating again.' :
    '旧版本进程没有完全退出，请重启电脑后再更新。';
  if (guard) {
    if (!await guard.wait(grace) && !guard.stopUmekoProcesses) throw Error(parentError);
  } else {
    while (alive(job.parentPid) && Date.now()<deadline) {
      await checkCancel();
      await sleep(75);
    }
  }
  const cleanup = async () => {
    await checkCancel();
    const message = job.language === 'en' ? 'Stopping background Umeko processes…' : '正在清理后台 Umeko 及相关进程…';
    status('cleaning', message);
    let exited;
    if (guard) exited = await guard.stopUmekoProcesses?.(cleanupJob.managedProcesses);
    else {
      const {discoveryIncomplete, inaccessibleCount = 0, discoveryFailed, discoveryError, denied} = await stopPosix(cleanupJob,parent);
      if (discoveryIncomplete || inaccessibleCount > 0 || discoveryFailed)
        status('cleaning', message, -1, {discoveryIncomplete:true, inaccessibleCount, discoveryFailed, denied,
          ...(discoveryIncomplete && discoveryError ? {discoveryError} : {})});
      exited = !alive(job.parentPid);
    }
    if (exited === false) {
      if (!guard || !onBlocked) throw Error(parentError);
      // A higher-integrity parent may still own the directory. Only the
      // interactive stop action may request elevation.
      while (!await guard.wait(0)) {
        const blockers = await guard.blockers();
        const message = blockers.length ? (job.language === 'en'
          ? `The installation folder is being used by: ${blockers.join(', ')}. Close them and try again.`
          : `安装目录正被这些程序使用：${blockers.join('、')}。请关闭它们后重试。`) : parentError;
        const error = Object.assign(Error(message), {blockers});
        if (!await onBlocked(error,{guard, language:job.language})) throw error;
      }
    }
  };
  await cleanup();
  let stage, backup, outcome, moved = false, activated = false;
  const renameOptions = {guard,language:job.language};
  try {
    stage = await fsp.mkdtemp(path.join(path.dirname(installDir),'.umeko-stage-'));
    await writeJSON(jobFile,{...job,stage});
    status('verifying','安装前再次校验 SHA-256…',0.05);
    if (await digest(job.archive) !== job.sha256) throw Error('安装包已改变，SHA-256 校验失败');
    status('extracting','正在解压安装包…',0.3);
    const archiveName = job.archiveName || path.basename(job.archive);
    if (archiveName.endsWith('.zip')) await extractZip(job.archive,stage);
    else if (archiveName.endsWith('.tar.gz')) await extractTar(job.archive,stage);
    else throw Error('不支持的更新包格式');
    const payload = path.join(stage,job.payloadRelative), resource = path.join(payload,job.resourceRelative);
    const info = await readJSON(path.join(resource,'build-info.json'));
    if (String(info.version).replace(/^v/,'') !== job.version.replace(/^v/,'').replace(/-minimal$/,'')) throw Error('安装包版本与发布版本不一致');
    if (job.edition && info.edition !== job.edition) throw Error('安装包版本类型不匹配');
    const arch = {AMD64:'x64',x86_64:'x64',aarch64:'arm64',arm64:'arm64',x64:'x64'}[info.architecture];
    if (arch !== process.arch || info.system !== {win32:'Windows',darwin:'Darwin',linux:'Linux'}[process.platform]) throw Error('安装包系统或架构不匹配');
    const relativeExe = path.relative(installDir,await fsp.realpath(job.executable));
    const realPayload = await fsp.realpath(payload);
    for (const required of [relativeExe, path.join(job.resourceRelative,'runtime/update-engine.mjs'),path.join(job.resourceRelative,'runtime/node',process.platform==='win32'?'node.exe':'bin/node')]) {
      const file = path.join(payload,required);
      if (!insideDirectory(payload,file) || !(await fsp.stat(file)).isFile() || !insideDirectory(realPayload,await fsp.realpath(file))) throw Error('更新包缺少必要运行文件');
    }
    if (process.platform === 'darwin' && payload.endsWith('.app')) {
      status('verifying',job.language === 'en' ? 'Verifying app signature…' : '正在校验应用签名…',0.8);
      verifyMacAppSignature(payload, job.language);
    }
    await cleanup();
    backup = installDir + '.previous-' + randomUUID();
    status('installing','正在安装新版本…',0.9);
    // Wait for a manual retry only while the old installation is still intact.
    await renameRetry(installDir,backup,{...renameOptions,onBlocked}); moved = true;
    try {await renameRetry(payload,installDir,renameOptions); activated = true;}
    catch (error) {await renameRetry(backup,installDir,renameOptions); moved = false; throw error;}
    await writeJSON(jobFile + '.result',{backup,stage,installDir,version:job.version});
    outcome = {backup, autoLaunch: job.autoLaunch !== false};
  } catch (error) {
    if (moved && !activated && !await exists(installDir)) {
      try {await renameRetry(backup,installDir,renameOptions);} catch (restore) {throw Error(`${error.message}；自动恢复失败，旧版本保存在 ${backup}：${restore.message}`);}
    }
    throw error;
  } finally {if (stage) await fsp.rm(stage,{recursive:true,force:true}).catch(()=>{});}
  status('complete',job.language === 'en' ? 'Installation complete.' : '安装完成。',1,outcome);
}

async function cleanup(job, jobFile) {
  // Older installers still invoke this command. A successful OS spawn alone
  // does not confirm that the new application's UI can start.
  if(!await exists(jobFile+'.started') || !await exists(jobFile+'.result'))return;
  const context=await readJSON(jobFile+'.started');
  const cache=await fsp.realpath(path.dirname(jobFile));
  if(await fsp.realpath(job.cache)!==cache || await fsp.realpath(context.updatesDir)!==path.dirname(cache))return;
  await cleanupStartup(context);
}

if (import.meta.main) {
  try {
    const [mode, jobFile, flag] = process.argv.slice(2);
    if(mode==='metadata') {
      const isCustom = flag === '--custom';
      let allowHttp = false;
      if (isCustom) {
        let parsed;
        try { parsed = new URL(jobFile); } catch { throw Error('版本检查地址无效'); }
        if (!['http:', 'https:'].includes(parsed.protocol) || !parsed.hostname || parsed.username || parsed.password || parsed.hash) {
          throw Error('版本检查地址无效');
        }
        allowHttp = parsed.protocol === 'http:';
      } else if(!/^https:\/\/api\.github\.com\/repos\/umeiko\/umeko-desktop(?:-cpp)?\/releases\/(latest|tags\/v[0-9A-Za-z.-]+)$/.test(jobFile)) {
        throw Error('版本检查地址无效');
      }
      const response=await request(jobFile, {allowHttp, connectTimeout: 20000}), chunks=[];let size=0;
      for await(const chunk of response){size+=chunk.length;if(size>2*1024*1024){response.destroy();throw Error('版本信息过大');}chunks.push(chunk);}
      emit({code:response.statusCode,body:Buffer.concat(chunks).toString('utf8')});
      process.exitCode=0;
    } else {
    const job = await readJSON(jobFile);
    if (!['cleanup','cleanup-startup'].includes(mode)) logFile = jobFile + '.log';
    if (mode === 'download') {
      const controller=new AbortController();
      const pause=()=>controller.abort();
      process.on('SIGTERM',pause);process.on('SIGINT',pause);
      const input=chunk=>{if(chunk.toString().includes('pause'))pause();};
      process.stdin.on('data',input);
      try {await download(job,request,{signal:controller.signal});}
      finally {process.stdin.removeListener('data',input);process.stdin.pause();}
    }
    else if (mode === 'prepare') await prepare(job,jobFile);
    else if (mode === 'install') await install(job,jobFile,{
      onBlocked:flag==='--interactive' ? waitForInstallRetry : undefined,
      onComplete:flag==='--interactive' && process.argv.includes('--hold-for-launch') ? async () => {
        if (!process.stdin.readableEnded) {
          process.stdin.resume();
          await once(process.stdin,'end');
        }
      } : undefined,
    });
    else if (mode === 'cleanup') await cleanup(job,jobFile);
    else if (mode === 'cleanup-startup') {
      try {os.setPriority(os.constants.priority.PRIORITY_LOW);} catch {}
      const controller=new AbortController();
      const abort=()=>controller.abort();
      process.on('SIGTERM',abort);process.on('SIGINT',abort);
      const input=chunk=>{if(chunk.toString().includes('abort'))abort();};
      process.stdin.on('data',input);
      if (typeof process.stdin.unref === 'function') process.stdin.unref();
      try {await cleanupStartup(job,{signal:controller.signal});}
      finally {
        process.off('SIGTERM',abort);process.off('SIGINT',abort);
        process.stdin.removeListener('data',input);
        process.stdin.pause();
      }
    }
    else throw Error('未知更新操作');
    }
  } catch (error) {const detail=error.downloadState || {};status(error.code==='PAUSED'?'paused':'error',detail.message || error.message,detail.progress ?? -1,detail);process.exitCode=error.code==='PAUSED'?0:1;}
}
