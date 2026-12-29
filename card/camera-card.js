// Camera card for Home Assistant: recent recordings from our Reolink NVR as a scrolling list, with
// one-tap playback, live view, and a camera grid. Data comes from our patched Reolink integration
// (/api/reolink/recordings, /still, /play). Ported from proto/charlie3.html.
// Releases are served from /local/camera-card/vX.Y.Z[-rcN]/, so the URL is the version stamp.
const VERSION = new URL(import.meta.url).pathname.match(/\/(v\d+\.\d+\.\d+(?:-rc\d+)?)\//)?.[1] ?? 'dev';
const MIN = 6e4, DAYMS = 864e5;
const FRESH = 5 * MIN; // an alert opened within this of its event shows live view; later, its recording (#26)
const WEEK = 7, MONTH = 30, MOST = 60; // days per older-recordings fetch: a month is ~1.5 s, the server takes at most 62
const PALETTE = ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181', '#9085e9']; // dataviz validator: passes on dark
const I = {
  person: '<circle cx="12" cy="7" r="4"/><path d="M4 21c0-4 4-7 8-7s8 3 8 7"/>',
  vehicle: '<path d="M3 16v-4l2.5-5h13l2.5 5v4z"/><circle cx="7.5" cy="16.5" r="1.8"/><circle cx="16.5" cy="16.5" r="1.8"/>',
  animal: '<circle cx="6.5" cy="10" r="1.8"/><circle cx="10" cy="5.5" r="1.8"/><circle cx="14" cy="5.5" r="1.8"/><circle cx="17.5" cy="10" r="1.8"/><path d="M8 18c0-3 2-6 4-6s4 3 4 6c0 2-2 2-4 2s-4 0-4-2z"/>',
  motion: '<path d="M3 12h4l2-5 4 10 2-5h6"/>',
  play: '<path d="M7 4.5v15l12.5-7.5z"/>',
  pause: '<path d="M6.5 4.5h4v15h-4zM13.5 4.5h4v15h-4z"/>',
  prev: '<path d="M5 5h2.5v14H5zM20 5v14L9 12z"/>',
  next: '<path d="M16.5 5H19v14h-2.5zM4 5v14l11-7z"/>',
  cal: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  chev: '<path d="M9 6l6 6-6 6"/>',
  doorbell: '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20.5a2 2 0 0 0 4 0"/>',
  wait: '<path d="M6 3h12M6 21h12M7.5 3v3.5L12 12l4.5-5.5V3M7.5 21v-3.5L12 12l4.5 5.5V21"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  snd: '<path d="M4 9.5h3.5L12 5v14l-4.5-4.5H4z"/><path d="M15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11"/>',
  mute: '<path d="M4 9.5h3.5L12 5v14l-4.5-4.5H4z"/><path d="M16 9.5l5 5M21 9.5l-5 5"/>',
  full: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
  unknown: '<circle cx="12" cy="12" r="8"/><path d="M9.8 9.5a2.3 2.3 0 1 1 3.2 2.1c-.6.3-1 .8-1 1.4v.5M12 16.5v.01"/>',
  tune: '<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  cam: '<rect x="2.5" y="6.5" width="14" height="11" rx="2"/><path d="M16.5 10.5l5-3v9l-5-3"/>',
  grip: '<circle cx="9" cy="6" r="1.3"/><circle cx="15" cy="6" r="1.3"/><circle cx="9" cy="12" r="1.3"/><circle cx="15" cy="12" r="1.3"/><circle cx="9" cy="18" r="1.3"/><circle cx="15" cy="18" r="1.3"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  info: '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.6v.01"/>',
  part: '<rect x="2.5" y="5" width="19" height="14" rx="2"/><rect x="11" y="10.5" width="7" height="5.5" stroke-dasharray="2 1.6"/>',
  down: '<path d="M10 15v4a3 3 0 0 0 3 3l4-9V2H5.7a2 2 0 0 0-2 1.7l-1.4 9a2 2 0 0 0 2 2.3zM17 2h3a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-3"/>',
};
const FILLED = new Set(['play', 'pause', 'prev', 'next', 'grip']);
const svg = (k, cls = '') => `<svg class="${FILLED.has(k) ? 'f ' : ''}${cls}" viewBox="0 0 24 24">${I[k]}</svg>`;

const STYLE = `
:host{display:block;--pg:var(--ha-card-background,var(--card-background-color,#1c1c1e));--cell:color-mix(in srgb,var(--txt) 8%,transparent);--cell2:color-mix(in srgb,var(--txt) 15%,transparent);--sep:var(--divider-color,#38383a);--txt:var(--primary-text-color,#f2f2f7);--mut:var(--secondary-text-color,#8e8e93);--acc:var(--primary-color,#0a84ff);--red:#ff453a}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
[hidden]{display:none!important}
button{font:inherit;color:inherit;background:none;border:0;padding:0;cursor:pointer}
button:disabled{opacity:.3;cursor:default}
svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;flex:none}
svg.f{fill:currentColor;stroke:none}
#app{position:relative;height:calc(100dvh - var(--header-height,56px) - env(safe-area-inset-top,0px));max-width:600px;margin:0 auto;border-radius:var(--ha-card-border-radius,12px);border:var(--ha-card-border-width,1px) solid var(--ha-card-border-color,var(--divider-color,#0002));box-shadow:var(--ha-card-box-shadow,none);display:flex;flex-direction:column;overflow:hidden;background:var(--pg);color:var(--txt);font:15px/1.3 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif;-webkit-font-smoothing:antialiased}
#player{height:min(84vw,506px,45%);flex:none;display:flex;flex-direction:column;background:#000}
#grid{display:grid;grid-template-columns:1fr 1fr;grid-template-rows:repeat(3,1fr);gap:2px;height:100%}
.tile{position:relative;overflow:hidden;text-align:left;background:var(--cell)}
.tile img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.tile .nm{position:absolute;left:8px;top:6px;font-size:12px;font-weight:600;color:#fff;text-shadow:0 1px 2px #000}
.tile .lv{position:absolute;right:6px;top:6px;font-size:9.5px;font-weight:700;letter-spacing:.06em;color:#fffc;background:#0006;border-radius:3px;padding:1px 4px}
#single{display:flex;flex-direction:column;height:100%}
#video{position:relative;flex:1;min-height:0;display:grid;place-items:center;overflow:hidden;background:#000}
#live{--video-max-height:100%}#live ha-camera-stream{display:block;width:100%;height:100%}
#video video,#video #live,#video #liveimg{position:absolute;inset:0;width:100%;height:100%;object-fit:contain}
#video.max{position:fixed;inset:0;z-index:20}
#cap{position:relative;max-width:84%;text-align:center;font-size:15px;color:var(--mut)}
#vcam{position:absolute;z-index:1;color:#fff;left:10px;bottom:8px;max-width:calc(100% - 20px);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:12px;font-weight:600;text-shadow:0 1px 2px #000;pointer-events:none}
#vcam.fl{max-width:calc(100% - 52px)}
#bflag{position:absolute;z-index:2;right:4px;bottom:0;width:36px;height:32px;display:grid;place-items:center;color:#fff;opacity:.45}
#bflag svg{width:16px;height:16px}#bflag[aria-pressed=true]{opacity:.9}#bflag[aria-pressed=true] svg{fill:currentColor;fill-opacity:.35}
#fnote{position:absolute;z-index:3;left:8px;right:8px;bottom:8px;display:flex;gap:6px;align-items:center;padding:6px;border-radius:12px;background:#000d;color:#fff}
#fnote input{flex:1;min-width:0;height:32px;padding:0 10px;border:0;border-radius:8px;background:#fff2;color:#fff;font:inherit;font-size:16px}
#fnote button{height:32px;padding:0 10px;border-radius:8px;font-size:13px;font-weight:600}#fnote button[type=submit]{background:var(--acc)}
#ctl{flex:none;display:flex;flex-direction:column;padding:2px 10px 4px;background:var(--pg)}
.pill{height:30px;min-width:44px;padding:0 10px;border-radius:15px;background:var(--cell2);font-size:13px;font-weight:600;display:inline-flex;align-items:center;justify-content:center;gap:4px}
.pill.red{background:var(--red);color:#fff}
.r2{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--mut);font-variant-numeric:tabular-nums}
.r2 span{min-width:44px}.r2 span:last-child{text-align:right}
#seek{flex:1;height:24px;margin:0;-webkit-appearance:none;appearance:none;background:transparent;--v:0%;--got:100%}#seek::-webkit-slider-runnable-track{height:4px;border-radius:2px;background:linear-gradient(to right,var(--txt) var(--v),var(--mut) var(--v) var(--got),var(--cell2) var(--got))}#seek::-moz-range-track{height:4px;border-radius:2px;background:linear-gradient(to right,var(--txt) var(--v),var(--mut) var(--v) var(--got),var(--cell2) var(--got))}#seek::-webkit-slider-thumb{-webkit-appearance:none;width:16px;height:16px;border:0;border-radius:50%;background:var(--txt);margin-top:-6px}#seek::-moz-range-thumb{width:16px;height:16px;border:0;border-radius:50%;background:var(--txt)}#seek:disabled{opacity:.4}
.r3{display:flex;align-items:center;gap:2px}.r3 .sp{flex:1}
.r3 button:not(.pill){flex:0 1 46px;min-width:34px;height:36px;display:grid;place-items:center;border-radius:20px;font-size:13px;font-weight:600}
.r3 button:active,.pill:active,.row:active{background:var(--cell2)}
#bplay svg{width:28px;height:28px}
.chips{flex:none;display:flex;gap:5px;padding:6px 10px;overflow-x:auto;scrollbar-width:none}
.chips::-webkit-scrollbar{display:none}
.chip{flex:none;height:30px;padding:0 8px;border-radius:15px;background:var(--cell);font-size:12px;display:inline-flex;align-items:center;gap:6px;white-space:nowrap}
.chip[aria-pressed=true]{background:var(--txt);color:var(--pg);font-weight:600}
.cd{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:4px}
#filters{padding-top:0;border-bottom:.5px solid var(--sep)}
#filters .sp{flex:1;min-width:0}
#cams .chip{padding:0 6px;user-select:none;-webkit-user-select:none}
.chip svg{width:15px;height:15px}
#filters .chip{padding:0 12px}
#kinds{flex:0 1 auto;min-width:0;padding:0}
#filters .chip span{font-size:17px;line-height:1}
#filters .chip svg{width:17px;height:17px}
#bdate{position:relative;overflow:hidden}  /* iOS sizes date fields wider than the chip; unclipped, it covered #bset */
#date{position:absolute;inset:0;opacity:0;width:100%;min-width:0;-webkit-appearance:none;appearance:none}
#feed{flex:1;overflow-y:auto;overflow-anchor:none;overscroll-behavior:contain;padding-bottom:calc(16px + env(safe-area-inset-bottom,0px))}
.dh{position:sticky;top:0;z-index:2;background:var(--pg);padding:8px 16px 6px}
.dh .tt{display:flex;justify-content:space-between;align-items:baseline;font-weight:700;font-size:16px}
.dh .tt span{font-weight:400;font-size:12px;color:var(--mut)}
.rib{position:relative;height:16px;margin-top:6px;border-radius:3px;background:var(--cell);overflow:hidden;cursor:pointer}
.rib i{position:absolute;top:0;bottom:0;min-width:2px;border-radius:1px}
.rib .fut{position:absolute;top:0;bottom:0;right:0;opacity:.5;background:repeating-linear-gradient(135deg,transparent 0 3px,var(--sep) 3px 5px)}
.hl{display:flex;justify-content:space-between;font-size:10px;color:var(--mut);margin-top:2px}
.row{display:flex;align-items:center;gap:12px;width:100%;text-align:left;padding:7px 16px;min-height:56px}
.row.on{background:#0a84ff26;box-shadow:inset 3px 0 var(--acc)}
.row.flash{animation:fl 1.2s}
@keyframes fl{0%,40%{background:var(--cell2)}}
.sw{position:relative;width:71px;height:40px;border-radius:6px;flex:none;overflow:hidden;background:var(--cell)}
.sw img{width:100%;height:100%;object-fit:cover;display:block}
.sw.stack{overflow:visible;box-shadow:4px -4px 0 -1px var(--sep),8px -8px 0 -2px var(--cell2);margin-right:6px}
.sw.stack img{border-radius:6px}
.sw b{color:#fff;position:absolute;right:3px;bottom:2px;font-size:10px;font-weight:600;background:#0009;border-radius:3px;padding:0 3px;font-variant-numeric:tabular-nums}
.tx{flex:1;min-width:0}
.t1{display:flex;align-items:center;gap:5px;font-weight:600;font-size:15px}
.t1 svg{flex:none;width:15px;height:15px;color:var(--mut)}
.t1 .em{flex:none;font-size:14px;line-height:1;filter:grayscale(1)}
.t1 .sd{min-width:0;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
.t1 .cn{font-weight:400;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.t2{font-size:13px;color:var(--mut);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.chev{color:var(--mut);transition:transform .2s}
.burst.open .chev{transform:rotate(90deg)}
.kids{background:var(--cell2)}
.sw b svg{width:11px;height:11px;display:block;margin:2px 0}
.kids .row{padding-left:28px;min-height:48px}
.kids .sw{width:59px;height:33px}
.untg{margin-top:6px;font-size:12.5px;color:var(--acc);padding:4px 0}
.end{padding:20px;text-align:center;font-size:12px;color:var(--mut)}
#toast{position:absolute;left:50%;bottom:calc(24px + env(safe-area-inset-bottom,0px));transform:translate(-50%,20px);opacity:0;transition:.25s;background:#2c2c2ef2;color:#fff;padding:10px 16px;border-radius:14px;font-size:14px;white-space:nowrap;pointer-events:none;z-index:9}
#toast.show{opacity:1;transform:translate(-50%,0)}
.panel{position:absolute;inset:0;z-index:8;background:var(--pg);display:flex;flex-direction:column}
.panel>header{flex:none;display:flex;align-items:center;gap:8px;padding:12px 16px 8px;border-bottom:.5px solid var(--sep)}
.panel>header h2{flex:1;margin:0;font-size:17px}
.panel>header button{width:36px;height:36px;display:grid;place-items:center;border-radius:18px}
.panel .how{font-size:13px;color:var(--mut);padding:10px 16px 4px}
.panel .how ol{margin:4px 0;padding-left:20px}
#tlist,#plist{flex:1;overflow-y:auto;padding:0 16px}
.tc{padding:10px 0;border-bottom:.5px solid var(--sep)}
.tc h3{margin:0 0 6px;font-size:15px;display:flex;align-items:center;gap:6px}
.tm{display:flex;align-items:baseline;gap:10px;padding:6px 0;font-size:14px}
.tm .nm{flex:none;width:64px}
.tm .st{flex:1;min-width:0;color:var(--mut);font-size:13px;font-variant-numeric:tabular-nums}
.panel footer{flex:none;display:flex;gap:8px;padding:10px 16px calc(12px + env(safe-area-inset-bottom,0px));border-top:.5px solid var(--sep)}
.panel footer button{flex:1;height:44px;border-radius:22px;font-weight:600;background:var(--cell2)}
#psave,#asave,#dsave{background:var(--acc)!important;color:#fff}
#aedit{flex:1;min-height:0;margin:8px 16px;padding:10px;resize:none;border-radius:10px;border:.5px solid var(--sep);background:var(--cell);color:inherit;font:12.5px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;tab-size:2;white-space:pre;overflow:auto}
#dbody{flex:1;min-height:0;overflow:auto;padding:4px 16px}
.drow{padding:12px 0;border-bottom:.5px solid var(--sep);font-size:15px}
.drow label{display:flex;align-items:center;gap:8px}
.drow label span{flex:1}
.drow input[type=checkbox]{width:20px;height:20px;accent-color:var(--acc)}
.drow select,.drow input[type=number]{font:inherit;color:inherit;background:var(--cell2);border:.5px solid var(--sep);border-radius:8px;padding:4px 6px;width:auto}
.drow input[type=number]{width:80px;text-align:right}
.drow p{margin:4px 0 0;font-size:13px;color:var(--mut)}
.drow p a{color:var(--acc)}
.drow.off{opacity:.4}
#aerr{margin:6px 16px 0;padding:8px 12px;border-radius:10px;background:#d5518122;font-size:13px}
#aerr ul{margin:4px 0 0;padding-left:18px}
.tabs{flex:none;display:flex;gap:4px;padding:8px 16px 0;border-bottom:.5px solid var(--sep)}
.tabs button{padding:8px 12px;font-size:14px;font-weight:600;color:var(--mut);border-bottom:2px solid transparent}
.tabs button[aria-selected=true]{color:var(--txt);border-color:var(--acc)}
.pane{flex:1;min-height:0;display:flex;flex-direction:column}
.pscroll{flex:1;min-height:0;overflow-y:auto}
.pscroll #plist{overflow:visible}
#plist{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(360px,100%),1fr));gap:14px;align-content:start;padding:14px 16px}
.pg{padding:12px;border:.5px solid var(--sep);border-radius:14px;min-width:0}
.pg header{display:flex;align-items:center;gap:6px;margin-bottom:8px}
.pg input{flex:1;min-width:0;font:inherit;font-size:16px;font-weight:600;color:inherit;background:none;border:0;border-bottom:1px dashed var(--sep);padding:2px 0}
.pwhen{display:flex;flex-wrap:wrap;align-items:center;gap:8px 16px;margin-top:10px;font-size:14px}
.pwhen label{display:flex;align-items:center;gap:6px}
.pwhen select,.pwhen input{flex:none;font:inherit;font-weight:400;color:inherit;background:var(--cell2);border:.5px solid var(--sep);border-radius:8px;padding:4px 6px}
.pwhen .pnote{flex-basis:100%;margin:-10px 0 4px}
.pline{flex-basis:100%;display:flex;flex-wrap:wrap;align-items:center;gap:6px}
.pline{padding-top:8px;border-top:.5px solid var(--sep)}
.pdays{display:flex;gap:3px;flex-basis:calc(100% - 38px)}
.pdays button{width:28px;height:28px;border-radius:14px;font-size:12px;font-weight:600;color:var(--mut);background:var(--cell2)}
.pdays button[aria-pressed=true]{background:var(--acc);color:#fff}
.phr{display:flex;align-items:center;gap:6px}
.padd{flex-basis:100%;text-align:left;color:var(--acc);font-size:13px;font-weight:600}
.pwhen .pnote:empty{display:none}
.pg .pdel{width:32px;height:32px;display:grid;place-items:center;border-radius:16px;color:var(--mut)}
#ppal{display:flex;flex-wrap:wrap;gap:6px;padding:10px 16px;border-bottom:.5px solid var(--sep);background:var(--cell2)}
#ppal .pcam{height:36px;font-size:13px}
.pcam .rm{width:22px;height:22px;margin-left:2px;display:grid;place-items:center;border-radius:11px;color:var(--mut)}
.pcam .rm svg{width:14px;height:14px}
.pcam .inf{width:24px;height:24px;margin:0 -6px 0 2px;display:grid;place-items:center;border-radius:12px;color:var(--acc)}
.pcam .inf svg{width:17px;height:17px}
.pcam:has(.rm) .inf{margin-right:-2px}
.pcams{display:flex;flex-wrap:wrap;gap:8px;min-height:60px;padding:8px;border-radius:12px;background:var(--cell2);border:1.5px dashed transparent}
.pcams.over,.pnew.over{border-color:var(--acc)}
.pcams .none{font-size:13px;color:var(--mut);align-self:center;padding:0 6px}
.pcam{display:flex;align-items:center;gap:6px;height:44px;padding:0 14px 0 6px;border-radius:10px;font-size:14px;font-weight:500;background:var(--pg);border:.5px solid var(--sep);box-shadow:0 1px 3px #0003;touch-action:none;user-select:none;-webkit-user-select:none;cursor:grab}
.pcam svg{width:18px;height:18px}
.pcam .gr{color:var(--mut);width:14px}
.pcam{position:relative}
.pcam .un{position:absolute;top:-6px;right:-6px;width:17px;height:17px;border-radius:9px;background:#f0a020;color:#fff;font-size:11px;font-weight:700;display:grid;place-items:center;box-shadow:0 0 0 2px var(--pg)}
.pcam.lift{opacity:.3}
.pn{display:flex;flex-direction:column;line-height:1.15}
.pn small{font-size:11px;font-weight:400;color:var(--mut)}
.vcam i{width:8px;height:8px;border-radius:4px;display:inline-block}
#vinfo,#winfo{position:absolute;inset:0;z-index:9;background:#0009;display:grid;place-items:center;padding:16px}
#vinfo[hidden],#winfo[hidden]{display:none}
#winfo header{display:flex;align-items:center;gap:8px}
#winfo h3{flex:1;margin:0;font-size:16px}
#winfo dl{margin:4px 0 0;font-size:14px}
#winfo dt{font-size:12px;color:var(--mut);margin-top:12px}
#winfo dd{margin:4px 0 0}
#wix{width:32px;height:32px;display:grid;place-items:center;border-radius:16px;color:var(--mut)}
.rw{position:relative}
.rw .row{padding-right:48px}
.ri{position:absolute;right:8px;top:50%;transform:translateY(-50%);width:36px;height:36px;display:grid;place-items:center;border-radius:18px;color:var(--mut)}
.ri svg{width:20px;height:20px}
#vinfo .vi,#winfo .vi{background:var(--pg);border-radius:14px;width:100%;max-width:560px;max-height:100%;overflow:auto;padding:14px;box-shadow:0 8px 30px #0008}
#vinfo header{display:flex;align-items:center;gap:8px;margin-bottom:10px}
#vinfo h3{flex:1;margin:0;font-size:17px}
#vix{width:32px;height:32px;display:grid;place-items:center;border-radius:16px;color:var(--mut)}
.vpic{position:relative;border-radius:10px;overflow:hidden;background:#000;aspect-ratio:4/3}
.vpic img{display:block;width:100%;height:100%;object-fit:cover}
#vbox{position:absolute;border:2px solid #fff;border-radius:3px;box-shadow:0 0 0 999px #0008}
.vpic .vnone{position:absolute;inset:0;display:grid;place-items:center;color:#fff9;font-size:13px}
.vpic .vnone[hidden]{display:none}
.vcam{display:flex;align-items:center;gap:6px;font-size:13px;color:var(--mut);margin:10px 0 2px}
#vinfo dl{margin:8px 0 0;font-size:14px}
#vinfo dt{font-size:12px;color:var(--mut);margin-top:10px}
#vinfo dd{margin:2px 0 0}
#pghost{position:fixed;z-index:10;pointer-events:none;transform:translate(-50%,-50%) scale(1.06);box-shadow:0 6px 18px #0006}
.pnew{display:flex;align-items:center;justify-content:center;gap:8px;width:100%;min-height:60px;border-radius:14px;border:1.5px dashed var(--sep);color:var(--acc);font-size:14px;font-weight:600}
.pnew small{font-weight:400;color:var(--mut)}
.pk{width:100%;max-width:440px;border-collapse:collapse;margin-top:10px;font-size:14px}
.pk th{font-size:12px;font-weight:600;color:var(--mut);text-align:center;padding:4px;width:96px}
.pk th:first-child{text-align:left;width:auto}
.pk td{padding:3px 4px;border-top:.5px solid var(--sep)}
.pk td+td{text-align:center}
.pnote{font-size:12px;color:var(--mut);padding:6px 4px 0}
.phush{display:grid;grid-template-columns:auto 1fr;align-items:center;gap:0 8px;margin-top:10px;font-size:14px;cursor:pointer}
.phush small{grid-column:2;font-size:12px;color:var(--mut)}
.ck{width:24px;height:24px;border-radius:6px;border:2px solid var(--mut);display:inline-grid;place-items:center;vertical-align:middle}
.ck[aria-pressed=true]{background:var(--acc);border-color:var(--acc)}
.ck[aria-pressed=true]::after{content:"";width:10px;height:5px;border:2px solid #fff;border-top:0;border-right:0;transform:translateY(-1px) rotate(-45deg)}
@media (max-width:600px){
.pcams{gap:6px;padding:6px}
.pcams .pcam{height:38px;padding:0 4px 0 2px;gap:4px;font-size:13px}
.pcams .pcam .gr{display:none}
.pcams .pcam .rm{margin-left:0}
}
@media (min-width:900px){
#app{max-width:none;display:grid;grid-template-columns:minmax(0,1fr) clamp(360px,32vw,460px);grid-template-rows:auto auto minmax(0,1fr)}
#player{grid-column:1;grid-row:1/4;height:auto;border-right:.5px solid var(--sep)}
#cams,#filters,#feed{grid-column:2;min-width:0}
#cams{grid-row:1;flex-wrap:wrap;padding-top:10px}#filters{grid-row:2}#feed{grid-row:3}
}
`;

const HTML = `
<div id="app">
  <section id="player">
    <div id="grid"></div>
    <div id="single" hidden>
      <div id="video">
        <span id="vcam"></span>
        <button id="bflag" aria-label="Something is wrong with this clip" hidden></button>
        <form id="fnote" hidden><input id="fnin" maxlength="500" placeholder="What's wrong with this clip? (optional)" enterkeyhint="send" aria-label="What's wrong with this clip"><button type="submit">Add</button><button type="button" id="fnx" aria-label="Remove the flag"></button></form>
        <video id="vid" playsinline muted hidden></video>
        <img id="liveimg" alt="" hidden>
        <div id="live"></div>
        <div id="cap"></div>
      </div>
      <div id="ctl">
        <div class="r2"><span id="tel"></span><input type="range" id="seek" aria-label="Seek" min="0" step="0.1"><span id="ttot"></span></div>
        <div class="r3">
          <button id="bprev" aria-label="Previous clip"></button>
          <button id="bback" aria-label="Skip back"></button>
          <button id="bplay" aria-label="Play/pause"></button>
          <button id="bfwd" aria-label="Skip forward"></button>
          <button id="bnext" aria-label="Next clip"></button>
          <span class="sp"></span>
          <button class="pill" id="bspeed" aria-label="Playback speed">1×</button>
          <button class="pill" id="blive">Live</button>
          <button id="bmute"></button>
          <button id="bfull" aria-label="Full screen"></button>
        </div>
      </div>
    </div>
  </section>
  <nav id="cams" class="chips"></nav>
  <div id="filters" class="chips">
    <div id="kinds" class="chips"><button class="chip" data-tag="" aria-pressed="true">All</button></div>
    <span class="sp"></span>
    <button class="chip" id="bdate" aria-label="Jump to a day"><input type="date" id="date" aria-label="Jump to a day"></button>
    <button class="chip" id="bset" aria-label="Settings"></button>
  </div>
  <main id="feed"><div id="more"></div></main>
  <div id="winfo" role="dialog" aria-modal="true" aria-labelledby="wit" hidden><div class="vi">
    <header><h3 id="wit"></h3><button id="wix" aria-label="Close"></button></header><dl id="wdl"></dl>
  </div></div>
  <section id="settings" class="panel" hidden>
    <header><h2>Settings</h2><button id="sclose" aria-label="Close"></button></header>
    <nav class="tabs" role="tablist"><button role="tab" data-tab="prefs" aria-selected="true">My feed</button><button role="tab" data-tab="tune" aria-selected="false" hidden>Auto-tune</button><button role="tab" data-tab="desc" aria-selected="false" hidden>Descriptions</button><button role="tab" data-tab="admin" aria-selected="false" hidden>Views setup</button></nav>
    <div class="pane" id="prefs">
      <div class="pscroll" id="pscroll">
      <div class="how">Just for you.<ol><li>Drag views into a group. A view is a camera, or part of one: tap it to see what it watches.</li><li>For each group, tick what shows in your feed and what pushes to your phone.</li></ol>Hidden clips aren't deleted: the filter buttons still find them.</div>
      <div id="ppal" aria-label="Views"></div>
      <div id="plist"></div>
      </div>
      <div id="vinfo" role="dialog" aria-modal="true" aria-labelledby="vit" hidden><div class="vi">
        <header><h3 id="vit"></h3><button id="vix" aria-label="Close"></button></header>
        <div class="vpic"><img id="vimg" alt=""><div id="vbox" hidden></div><div class="vnone" id="vnone" hidden>No picture right now</div></div>
        <div class="vcam" id="vcamline"></div><dl id="vdl"></dl>
      </div></div>
      <footer><button id="psave">Save</button></footer>
    </div>
    <div class="pane" id="tune" hidden>
      <div class="how">Each camera keeps its own sensitivity where the AI finds few false alarms: down when they run over the camera's monthly budget, back up after a quiet week. Budgets are under <code>tuning:</code> in Views setup.</div>
      <div id="tlist"></div>
    </div>
    <div class="pane" id="desc" hidden>
      <div class="how">AI alert descriptions and their cost, for the whole house.</div>
      <div id="dbody"></div>
      <footer><button id="dsave">Save</button></footer>
    </div>
    <div class="pane" id="admin" hidden>
      <div class="how">Everyone's views, and how alerts are worded and tuned. Save checks these first: if something's wrong it says what, and nothing changes. A good save takes effect in a few seconds. The last version is kept as camera_alerts.yaml.prev.</div>
      <div id="aerr" role="alert" hidden></div>
      <textarea id="aedit" spellcheck="false" autocapitalize="off" autocomplete="off" aria-label="Alert settings (YAML)"></textarea>
      <footer><button id="arevert">Undo changes</button><button id="asave">Save</button></footer>
    </div>
  </section>
  <div id="toast"></div>
</div>`;

// ---- time helpers: everything is the house's clock (Home Assistant's timezone, which the NVR keeps), not the phone's
let TZ; // set at mount; unset falls back to the phone's zone
const dtf = (o) => { let f; return () => f ??= new Intl.DateTimeFormat('en-US', { ...o, timeZone: TZ }); };
const fmt = (o) => { const f = dtf(o); return (t) => f().format(t); }; // one formatter each: toLocale* builds one per call
const partsF = dtf({ hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', second: 'numeric' });
// The house's wall clock at instant t, as if it were UTC: day arithmetic on it is plain division.
const wall = (t) => { const p = {}; for (const { type, value } of partsF().formatToParts(t)) p[type] = +value; return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second); };
const off = (t) => wall(t) - Math.floor(t / 1000) * 1000;
const unwall = (w) => w - off(w - off(w)); // second pass: the first guess can land across a DST change
const dayNo = (t) => Math.floor(wall(t) / DAYMS);
const dayStart = (i) => unwall((dayNo(Date.now()) - i) * DAYMS);
const dayIndex = (t) => dayNo(Date.now()) - dayNo(t);
const iso = (t) => new Date(wall(t)).toISOString().slice(0, 10);
const fromIso = (s) => unwall(Date.parse(s)); // house midnight of a YYYY-MM-DD
const hm = fmt({ hour: 'numeric', minute: '2-digit' });
const wkL = fmt({ weekday: 'long', month: 'short', day: 'numeric' }), wmd = fmt({ weekday: 'short', month: 'short', day: 'numeric' }), md = fmt({ month: 'short', day: 'numeric' });
const zoneF = dtf({ timeZoneName: 'short' });
// " PST" when the phone's clock reads differently from the house's at t; else nothing.
const zone = (t) => off(t) === -new Date(t).getTimezoneOffset() * MIN ? '' : ' ' + zoneF().formatToParts(t).find((p) => p.type === 'timeZoneName').value;
const at = (a, b) => hm(a) + (b ? '–' + hm(b) : '') + zone(a);
const dayName = (i) => i === 0 ? 'Today' : i === 1 ? 'Yesterday' : wkL(dayStart(i));
const errText = (e) => e?.body?.message || e?.message || e?.error || e?.status_code || String(e);
const ago = (t) => { const m = (Date.now() - t) / MIN; return m < 1 ? 'just now' : m < 60 ? `${Math.floor(m)} min ago` : m < 360 ? `${Math.floor(m / 60)} hr ago` : ''; };
const clock = (s) => { s = Math.max(0, Math.floor(s)); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, x = String(s % 60).padStart(2, '0'); return h ? `${h}:${String(m).padStart(2, '0')}:${x}` : `${m}:${x}`; };
const short = (s) => s < 60 ? `${Math.round(s)}s` : s < 3600 ? `${Math.round(s / 60)}m` : `${Math.floor(s / 3600)}h ${Math.round(s / 60) % 60}m`;
const len = (c) => (c.end - c.start) / 1000;
const KN = { doorbell: 'Rang the bell', person: 'Person', vehicle: 'Vehicle', animal: 'Animal' };
const ordered = (tags) => ['doorbell', 'person', 'vehicle', 'animal'].filter((t) => tags.includes(t));
const kind = (tags, sched, evs = []) => [...evs.map((x) => EVN.get(x) || x), sched && 'Scheduled', ...ordered(tags).map((t) => KN[t])].filter(Boolean).join(' · ') || 'Motion';
// Several alerts in one clip often repeat a sentence ("There is a cat."): each is said once.
const unsaid = (said) => [...new Set(said.flatMap((t) => t.split(/(?<=[.!?])\s+/)).filter(Boolean))].join(' ');
// What an alert said about it, when one did; else what a box saw and what the NVR tagged it.
const label = (c) => c.box ? c.box.events.map((x) => EVN.get(x) || x).join(' · ') : unsaid(c.said) || kind(c.tags, c.sched, c.events);
const EMOJI = { person: '🚶', vehicle: '🚗', animal: '🐕', doorbell: '🔔' };
const emoji = (e) => `<span class="em" aria-hidden="true">${esc(e)}</span>`;
const kindIcons = (tags) => ordered(tags).map((t) => emoji(EMOJI[t])).join('');
const eventIcon = (id) => (EVE.has(id) ? emoji(EVE.get(id)) : svg('part'));
const eventIcons = (ids) => [...new Set(ids.map(eventIcon))].join('');
const icons = (c) => eventIcons(c.events) + (c.sched ? svg('clock') : '') + (c.tags.length ? kindIcons(c.tags) : c.sched || c.events.length ? '' : svg('motion'));
const esc = (s) => String(s).replace(/[&<>"]/g, (ch) => `&#${ch.charCodeAt(0)};`);

// ---- feed settings (#24): each person's groups of views (#35), and which kinds of clip each group shows
const EVN = new Map(); // a box's event id (#47), like "mailbox.opened" -> its name, from the views
const EVE = new Map(); // ... -> its emoji, when the admin gave it one (#44)
const KINDS = { person: 'People', vehicle: 'Cars', animal: 'Animals', doorbell: 'Door bell', motion: 'Motion only', sched: 'Scheduled recordings' };
const FEED_DEFAULT = ['person', 'vehicle', 'animal', 'doorbell', 'motion'];
// A scheduled recording with tags counts as what was tagged; only a plain one is 'sched'.
const kindsOf = (e) => [...e.tags.length ? e.tags : [e.sched ? 'sched' : 'motion'], ...e.events || []];
// The integration's views, in camera order; a camera it has none for is one view that can't alert.
function viewsFor(server, chs, nameOf) {
  return chs.flatMap((ch) => {
    const vs = (server || []).filter((v) => v.ch === ch).map((v) => ({ ...v, push: true }));
    for (const v of vs) for (const x of v.events || []) { EVN.set(x.id, x.name); x.emoji ? EVE.set(x.id, x.emoji) : EVE.delete(x.id); }
    return vs.length ? vs : [{ key: `cam${ch}`, ch, name: nameOf(ch), kinds: Object.keys(KINDS).filter((k) => k !== 'sched'), push: false }];
  });
}
// The view a clip of this kind belongs to; a camera's first view takes what none lists (scheduled, too).
// A clip's kinds are its camera's own view's; a box's event (#47), "view.event", is that boxed view's.
const viewOf = (vs, ch, k) => (k.includes('.') ? vs.find((v) => v.key === k.split('.')[0])
  : vs.find((v) => v.ch === ch && !v.box && v.kinds.includes(k)) || vs.find((v) => v.ch === ch && !v.box));
// What a view offers to pick: a boxed view its events, any other the camera's kinds and its own (#44).
// A kind people only silence (bugs) isn't one: it's a group's checkbox instead.
const offers = (v) => [...v.box ? [] : v.kinds, ...(v.events || []).filter((x) => !x.silence).map((x) => x.id)];
const NEW_GROUP = () => ({ feed: [...FEED_DEFAULT], push: [], silence: [], pace: 'all', level: 'normal', ring: 'critical' });
// Saved groups, minus views that are gone. A view can be in several groups (#37); nothing saved yet is one
// group with every view, and a view in no group shows and pushes nothing (the palette marks it).
function groupsFor(prefs, vs) {
  const keys = vs.map((v) => v.key), saved = prefs?.groups || [];
  if (!saved.length) return [{ name: 'All cameras', views: [...keys], ...NEW_GROUP() }];
  return saved.map((g) => {
    const views = (g.views || []).filter((k) => keys.includes(k));
    // COMPAT: remove after 2027-01-03 (groups of cameras, saved before views): each takes its cameras' views
    for (const v of vs) if ((g.cams || []).includes(v.ch) && !views.includes(v.key)) views.push(v.key);
    return { name: g.name, feed: [...g.feed], push: [...g.push || []], silence: [...g.silence || []], views, pace: g.pace || 'all', level: g.level || 'normal', ring: g.ring || 'critical', ...g.when ? { when: copyWhen(g.when) } : {}, ...g.false_alarms ? { false_alarms: true } : {} };
  });
}
const copyWhen = (w) => w.map((r) => ({ days: [...r.days], ...r.hours ? { hours: [...r.hours] } : {} }));
// Each view's feed kinds: all its groups' together
function feedOf(gs) {
  const m = new Map();
  for (const g of gs) for (const v of g.views) m.set(v, new Set([...m.get(v) || [], ...g.feed]));
  return m;
}
// Views' own kinds by name: several views can each have a Bugs, which people see as one
function byName(evs) {
  const m = new Map();
  for (const x of evs) m.set(x.name, [...m.get(x.name) || [], x]);
  return [...m];
}
// The kinds people only silence (bugs) a group's views offer, by name: one checkbox each, covering every view's.
// A view added later to a group that silences them is silenced too.
function hushes(g, vs) {
  return byName(vs.filter((v) => g.views.includes(v.key)).flatMap((v) => v.events || []).filter((x) => x.silence))
    .map(([name, evs]) => ({ name, emoji: evs.find((x) => x.emoji)?.emoji || '', ids: evs.map((x) => x.id), on: evs.some((x) => (g.silence || []).includes(x.id)) }));
}
// The filter buttons for views' own kinds (#82): one per name, those people only silence last
const eventChips = (vs) => byName(vs.flatMap((v) => v.events || [])).map(([name, evs]) => ({ name, ids: evs.map((x) => x.id), icon: (evs.find((x) => x.emoji) || evs[0]).id, silence: evs.every((x) => x.silence) }))
  .sort((a, b) => a.silence - b.silence);
const withHush = (g, vs) => ({ ...g, silence: hushes(g, vs).filter((h) => h.on).flatMap((h) => h.ids) });
// Each view's silenced kinds (bugs): those every one of its groups silences, as any other group still shows them
function hushOf(gs) {
  const m = new Map();
  for (const g of gs) for (const v of g.views) m.set(v, m.has(v) ? new Set([...m.get(v)].filter((x) => (g.silence || []).includes(x))) : new Set(g.silence || []));
  return m;
}
// The box events a clip is in this feed for, and their view: the clip is named and worded as those (#47)
const boxOf = (e, feed, vs, asked = new Set()) => {
  const evs = e.events.filter((k) => vs.find((v) => v.key === k.split('.')[0])?.box
    && (asked.size ? asked.has(k) : feed.get(k.split('.')[0])?.has(k)));
  return evs.length ? { view: viewOf(vs, e.cam, evs[0]), events: evs } : null;
};
// An event since taken out of the settings has no name left to show: its old clips go by the rest
const named = (e) => ({ ...e, events: e.events.filter((k) => EVN.has(k)) });
// One row per thing that happened in a recording (#48): its camera's detections of a kind, any within GAP of
// the last together (a street's cars would chain a person in). A note goes to the latest moment begun by its
// time: alerts keep theirs at the detection. No detection: one row, as before.
const GAP = 45000, NOTE_LEAD = 3000;
// Each camera's detections in order, with the latest end so far: one can outlast those after it (#75)
function detIndex(dets) {
  const by = new Map();
  for (const d of [...dets].sort((a, b) => a.start - b.start)) {
    const x = by.get(d.ch) || by.set(d.ch, { ds: [], until: [] }).get(d.ch);
    x.until.push(Math.max(x.until.at(-1) ?? 0, d.end)); x.ds.push(d);
  }
  return by;
}
// Every detection that could overlap recording e, and few others: moments() makes the exact cut
function near(by, e) {
  const { ds, until } = by.get(e.cam) || { ds: [], until: [] };
  const first = (yes) => { let a = 0, b = ds.length; while (a < b) { const m = (a + b) >> 1; yes(m) ? b = m : a = m + 1; } return a; };
  return ds.slice(first((i) => until[i] > e.start), first((i) => ds[i].start >= e.end));
}
// What the AI saw where it looks at every motion (#63): a clip is filed under that too, whatever set the camera off
const sawOf = (notes) => notes.flatMap((n) => n.why?.saw || []);
const wordsOf = (notes) => ({ notes, said: [...new Set(notes.filter((n) => n.text).map((n) => n.text))], events: [...new Set(notes.filter((n) => n.event).map((n) => n.event))] });
const noted = (notes) => (notes || []).map((n) => ({ ...n, t: n.t * 1000 }));
function moments(e, dets) {
  const ms = [], last = {};
  for (const d of dets.filter((x) => x.ch === e.cam && x.start < e.end && x.end > e.start)) {
    const m = last[d.kind];
    if (m && d.start <= m.until + GAP) m.until = Math.max(m.until, d.end);
    else ms.push(last[d.kind] = { at: Math.max(d.start, e.start), until: d.end, kind: d.kind, notes: [] });
  }
  if (!ms.length) return [{ ...e, at: e.start, until: e.end }];
  ms.sort((a, b) => a.at - b.at);
  for (const n of e.notes) { // a why (#24) knows its kind: a car's reasons go to the cars' moment
    const mine = ms.filter((m) => m.kind === n.why?.kind), pool = mine.length ? mine : ms;
    (pool.findLast((m) => m.at - NOTE_LEAD <= n.t) || pool[0]).notes.push(n);
  }
  return ms.map((m) => {
    const { notes } = m;
    return { ...e, key: `${e.cam}:${m.at}:${m.kind}`, at: m.at, until: Math.min(m.until, e.end), split: true, tags: [...new Set([m.kind, ...sawOf(notes)])].sort(), ...wordsOf(notes) };
  });
}
// Alerts no recording holds yet (#77), as rows of their own until one does. A recording takes the notes from
// up to 5 s before it to its end (LEAD in descriptions.py), so an alert is always in one place or the other.
const waitingOf = (alerts, recs) => alerts.map((a) => ({ ...a, at: a.t * 1000 }))
  .filter(({ ch, at }) => !recs.some((r) => r.cam === ch && r.start - 5000 <= at && at < r.end))
  .map(({ ch, at, picture, notes: ns }) => {
    const notes = noted(ns), kinds = notes.map((n) => n.why?.kind).filter((k) => k && k !== 'motion');
    return { key: `${ch}:${at}:waiting`, cam: ch, start: at, end: at, at, until: at, split: true, waiting: picture, tags: [...new Set([...kinds, ...sawOf(notes)])].sort(), ...wordsOf(notes) };
  });
// Why a moment was or wasn't alerted and described (#24), from the notes the integration keeps: per view, lines.
const ONE = { person: 'person', vehicle: 'car', animal: 'animal', doorbell: 'doorbell', motion: 'motion' };
const SETTINGS_DESC = 'Settings › Descriptions';
const ALERTED = {
  sent: (w) => `Alerted ${w.to?.length ? w.to.join(', ') : 'someone'}`,
  burst: () => 'Not alerted: everyone who gets it had already had a few alerts in this burst (each group’s pace, in Settings › My feed)',
  false_alarm: () => 'Not alerted: Auto-Tune judged it a false alarm', // records from before #19
  hours: (w, vn) => `Not alerted: no one gets ${ONE[w.kind] || w.kind} alerts from ${vn} at this day and time (Settings › My feed)`,
  nobody: (w, vn) => `Not alerted: no one gets ${ONE[w.kind] || w.kind} alerts from ${vn} (Settings › My feed)`,
  no_view: (w) => `Not alerted: no view watches for a ${ONE[w.kind] || w.kind} on this camera`,
  silenced: (w) => `Not alerted: AI saw ${(w.silenced || []).map((x) => (EVN.get(x) || x).toLowerCase()).join(', ')}, which everyone who gets these silences (Settings › My feed)`,
  nothing: () => 'Not alerted: AI is sure nothing was there, and everyone who gets these silences false alarms (Settings › My feed)',
};
const LOOKED = {
  described: 'Described by AI',
  caption: 'Described by AI for the feed: this view describes these even without an alert',
  tune: 'Described by AI, to check it for Auto-Tune',
  cooldown: `Not described: it came within the cooldown after this view’s last description (${SETTINGS_DESC})`,
  off: `Not described: describing is off (${SETTINGS_DESC})`,
  motion: 'Not described: motion alone never is',
  plain: 'Not described: this view’s alerts are always plain',
  limit: `Not described: today’s limit was used up (${SETTINGS_DESC})`,
  no_pictures: 'Not described: no pictures came from the camera',
  no_footage: 'Not described: there was no recording to look at',
  failed: 'Not described: the AI didn’t answer',
  none: 'Not described: only alerts are described, unless a view asks for every one',
};
const BOXED = {
  no_footage: () => 'No footage of the outlined part to check',
  unchanged: () => 'Nothing changed in the outlined part, so nothing more was checked',
  changed: (w) => ({ asked: `Something changed in the outlined part; AI was asked about ${(w.checked || []).map((x) => EVN.get(x) || x).join(', ')}`,
    cooldown: `Something changed in the outlined part; AI wasn’t asked, within the cooldown (${SETTINGS_DESC})`,
    off: `Something changed in the outlined part; AI wasn’t asked, describing is off (${SETTINGS_DESC})`,
    failed: 'Something changed in the outlined part; AI was asked but didn’t answer' }[w.asked] || 'Something changed in the outlined part'),
};
function whyLines(notes, events, vs) {
  const by = new Map();
  for (const { why: w } of notes) {
    if (!w) continue;
    const v = vs.find((x) => x.key === w.view), vn = v?.name || 'this camera';
    const lines = by.get(vn) || by.set(vn, []).get(vn);
    const add = (s) => { if (s && !lines.includes(s)) lines.push(s); };
    if (w.box) {
      add(BOXED[w.box]?.(w));
      const saw = events.filter((x) => x.startsWith(`${w.view}.`)).map((x) => EVN.get(x) || x);
      if (w.box === 'changed') add(saw.length ? `Saw: ${saw.join(', ')}` : 'None of its events happened');
      if (w.to?.length) add(`Alerted ${w.to.join(', ')}`);
    } else {
      add(ALERTED[w.alert]?.(w, vn));
      if (w.checked) {  // the view's own kinds (#44), asked along with the description
        const saw = events.filter((x) => w.checked.includes(x)).map((x) => EVN.get(x) || x);
        add(`AI was asked about ${w.checked.map((x) => EVN.get(x) || x).join(', ')}: ${saw.length ? `saw ${saw.join(', ')}` : 'none of them'}`);
      }
      // one describing line a view: a described detection beats the moment's others
      const look = LOOKED[w.look], had = lines.findIndex((l) => Object.values(LOOKED).includes(l));
      if (had < 0) add(look);
      else if (look?.startsWith('Described') && !lines[had].startsWith('Described')) lines[had] = look;
    }
  }
  return [...by].map(([view, lines]) => ({ view, lines }));
}
// A camera no view knows yet still shows, rather than be lost
const shown = (e, feed, vs, hush = new Map()) => !(e.events || []).some((x) => hush.get(x.split('.')[0])?.has(x))
  && kindsOf(e).some((k) => { const v = viewOf(vs, e.cam, k); return v ? !!feed.get(v.key)?.has(k) : true; });

class CameraCard extends HTMLElement {
  setConfig(config) { this._config = config || {}; }
  getCardSize() { return 12; }
  set hass(h) {
    this._hass = h;
    if (!this._started) { this._started = true; mount(this, this._config); }
  }
  get hass() { return this._hass; }
  connectedCallback() { this._timers?.start(); }
  disconnectedCallback() { this._timers?.stop(); }
}

function mount(host, config) {
  TZ = host.hass.config?.time_zone;
  const root = host.attachShadow({ mode: 'open' });
  root.innerHTML = `<style>${STYLE}</style>${HTML}`;
  const $ = (s) => root.querySelector(s);
  const api = (path) => Promise.race([host.hass.callApi('GET', path), new Promise((_, no) => setTimeout(() => no(new Error('timed out')), 15000))]);
  const S = { cams: [], recs: new Map(), dets: new Map(), byId: new Map(), alerts: new Map(), asked: 0, hidden: [], loaded: -1, oldest: 0, showHidden: false, groups: [], views: [], pick: new Set(), tags: new Set(), view: { mode: 'grid' }, speed: 1, all: [], next: 0, quiet: null, open: new Set(), seeking: false, playSeq: 0, gen: 0, muted: true };
  const cam = {};
  const camDot = (ch) => PALETTE[S.cams.findIndex((c) => c.ch === ch) % PALETTE.length];

  // ---- data
  const toRec = (r) => {
    const notes = noted(r.notes);
    return { id: r.id, cam: r.ch, start: Date.parse(r.start), end: Date.parse(r.end), tags: [...new Set([...r.tags, ...sawOf(notes)])].sort(), untagged: r.untagged, ...wordsOf(notes) };
  };
  // Home Assistant's history of each camera's detections (#48), kept as far back as its recorder keeps them, and
  // the last two days' alerts
  const takeDets = (j) => {
    for (const d of j.detections || []) S.dets.set(`${d.ch}|${d.kind}|${d.start}`, { ...d, start: d.start * 1000, end: d.end * 1000 });
    for (const a of j.alerts || []) S.alerts.set(`${a.ch}|${a.t}`, a);
  };
  async function fetchDays(newest, oldest) { // day indexes, inclusive
    const j = await api(`reolink/recordings?from=${iso(dayStart(oldest))}&to=${iso(dayStart(newest))}`);
    return j;
  }
  // The next days past what's loaded: a week first, so opening stays quick (#74), then a month at a time.
  // A jump to day upTo gets all it needs at once.
  async function loadOlder(upTo) {
    const from = S.loaded + 1, step = S.loaded > 0 ? MONTH : WEEK;
    const to = Math.min(Math.max(S.loaded + step, Math.min(upTo, S.loaded + MOST)), S.days);
    const j = await fetchDays(from, to);
    for (const r of j.recordings) S.recs.set(r.id, toRec(r));
    takeDets(j);
    S.loaded = to;
    filter();
  }
  function filter() {
    const ids = S.pick.size ? S.pick : new Set(S.cams.map((c) => c.ch));
    const dets = detIndex(S.dets.values());
    const recs = [...S.recs.values()].filter((c) => ids.has(c.cam)).sort((a, b) => a.start - b.start);
    const events = [...merge(recs).flatMap((e) => moments(e, near(dets, e))), ...waitingOf([...S.alerts.values()].filter((a) => ids.has(a.ch)), recs)].map(named).sort((a, b) => a.at - b.at);
    S.byId = new Map(events.map((e) => [e.key, e]));
    // A kind chip asks for those clips, so it overrides the settings; otherwise the settings hide what they hide.
    const fd = feedOf(S.groups), hush = hushOf(S.groups);
    for (const e of events) e.box = boxOf(e, fd, S.views, S.tags);
    S.hidden = !S.tags.size && !S.showHidden ? events.filter((e) => !shown(e, fd, S.views, hush)) : [];
    S.all = events.filter((e) => S.tags.size ? [...e.tags, ...e.events].some((k) => S.tags.has(k)) : S.showHidden || shown(e, fd, S.views, hush));
  }
  // The integration hands out recordings in 5-minute slices; the NVR's own files are what count.
  // A motion file is one event: merge its slices and their tags. An always-save file (about an hour,
  // opened on the hour) splits wherever the tags change, so a sighting inside it is its own row.
  function merge(slices) {
    const span = new Map();
    for (const c of slices) {
      const k = `${c.cam}|${c.id.split('|')[4]}`, x = span.get(k);
      span.set(k, x ? [Math.min(x[0], c.start), Math.max(x[1], c.end)] : [c.start, c.end]);
    }
    // The NVR's file names don't say (reolink_aio can't parse ours), so judge by the file's shape.
    const shape = (k) => { const [a, b] = span.get(k), past = wall(a) / 1000 % 3600; return b - a >= 20 * MIN || past <= 15 || past >= 3585; };
    // The NVR also splits a motion file on the hour: that continuation is part of the motion event.
    const alias = new Map(), prev = {};
    for (const [k, [a, b]] of [...span].sort((x, y) => x[1][0] - y[1][0])) {
      const p = prev[k.split('|')[0]];
      alias.set(k, p && !shape(alias.get(p)) && a - span.get(p)[1] <= 2000 && b - a < 20 * MIN && shape(k) ? alias.get(p) : k);
      prev[k.split('|')[0]] = k;
    }
    const isSched = (k) => shape(alias.get(k));
    const out = [], last = {};
    for (const c of slices) {
      const e = last[c.cam], f = c.id.split('|'), fk = alias.get(`${c.cam}|${f[4]}`), sched = isSched(fk);
      if (e && e.fk !== fk && len(c) < 10 && c.start <= e.end + 2000) continue; // a seconds-long stub at a file change: part of e
      if (e && e.fk === fk && c.start - e.end <= 2000 && (!sched || c.tags.join() === e.tags.join())) {
        if (c.end > e.end) { e.end = c.end; e.id = e.id.replace(/[^|]+$/, f[6]); }
        if (!sched) e.tags = [...new Set([...e.tags, ...c.tags])].sort();
        e.said = [...new Set([...e.said, ...c.said])];
        e.events = [...new Set([...e.events, ...c.events])];
        e.notes = [...e.notes, ...c.notes];
      } else {
        if (e && e.fk !== fk && e.end - e.start < 10000 && c.start <= e.end + 2000) e.drop = true; // ... or just before it
        out.push(last[c.cam] = { ...c, fk, sched, key: `${c.cam}:${c.start}` });
      }
    }
    return out.filter((e) => !e.drop);
  }
  // Short clips on one camera less than a minute apart collapse into one burst row.
  function dayUnits(i) {
    const a = dayStart(i), b = dayStart(i - 1);
    const inDay = S.all.filter((c) => c.at >= a && c.at < b);
    const runs = [], last = {};
    for (const c of inDay) {
      if (c.waiting) { runs.push([c]); continue; } // on its own, so a burst can't hide it
      const r = last[c.cam], p = r && r[r.length - 1];
      if (p && len(p) < 120 && len(c) < 120 && c.at - p.until < MIN) r.push(c);
      else runs.push(last[c.cam] = [c]);
    }
    const units = runs.flatMap((r) => r.length >= 3 ? [r] : r.map((c) => [c]));
    units.sort((x, y) => y[y.length - 1].at - x[x.length - 1].at);
    return { a, inDay, units };
  }

  // ---- stills: fetched with the user's token, a few at a time, only for rows on screen
  const stillQ = [], stillUrls = new Map();
  let stillBusy = 0;
  const stillIO = new IntersectionObserver((es) => {
    for (const e of es) {
      const el = e.target;
      if (e.isIntersecting) { stillIO.unobserve(el); stillQ.push(el); }
    }
    pumpStills();
  }, { root: root.querySelector('#feed'), rootMargin: '300px' });
  async function pumpStills() {
    while (stillBusy < 4 && stillQ.length) {
      const el = stillQ.pop(); // newest request first: what the user scrolled to last
      if (!el.isConnected) continue;
      const key = el.dataset.still;
      stillBusy++;
      (async () => {
        try {
          let url = stillUrls.get(key);
          if (url) { stillUrls.delete(key); stillUrls.set(key, url); } // most recently used last
          else {
            const r = await host.hass.fetchWithAuth(`/api/reolink/${key}`);
            if (!r.ok) throw new Error(r.status);
            url = URL.createObjectURL(await r.blob());
            stillUrls.set(key, url);
            if (stillUrls.size > 300) { const [k, u] = stillUrls.entries().next().value; stillUrls.delete(k); URL.revokeObjectURL(u); }
          }
          el.insertAdjacentHTML('afterbegin', `<img alt="" src="${url}">`);
        } catch { /* leave the grey box */ } finally { stillBusy--; pumpStills(); }
      })();
    }
  }
  const stillKey = (c) => c.waiting ? `alert-picture/${c.waiting}` : `still/${c.cam}/${c.split ? Math.floor(c.at / 1000) + 1 : Math.floor(c.start / 1000) + Math.min(3, Math.floor(len(c) / 2))}`;

  // ---- feed rendering
  const feed = $('#feed'), more = $('#more');
  const stillHTML = (c, badge, cls = '') => `<span class="sw ${cls}" data-still="${stillKey(c)}">${badge && `<b>${badge}</b>`}</span>`;
  // A camera's name, or on a camera seen as several views, the view's (the street, rather than the doorbell)
  const vname = (v) => S.views.filter((x) => x.ch === v.ch).length > 1 ? v.name : cam[v.ch].short;
  function rowHTML(c) {
    const v = c.box?.view || viewOf(S.views, c.cam, ordered(c.tags)[0] || 'motion');
    const camName = S.pick.size !== 1 ? `<span class="cn"><span class="cd" style="background:${camDot(c.cam)}"></span>${esc(v ? vname(v) : cam[c.cam].short)}</span>` : '';
    const soon = Date.now() - c.at < FRESH; // by then the recorder has listed it, if there is one
    const sub = [at(c.at, !c.split && len(c) >= 300 && c.end), c.waiting ? (soon ? 'recording on its way' : 'no recording') : ago(c.at)].filter(Boolean).join(' · ');
    return `<div class="rw"><button class="row" data-play="${c.key}" data-t="${c.at}" aria-label="${esc(label(c))} ${esc(cam[c.cam].name)} ${at(c.at)}">
      ${stillHTML(c, c.waiting ? (soon ? svg('wait') : '') : short(len(c)))}
      <span class="tx"><span class="t1">${icons(c)}<span class="sd">${esc(label(c))}</span></span><span class="t2">${camName ? camName + ' · ' : ''}${sub}</span></span></button>`
      + `<button class="ri" data-why="${c.key}" aria-label="Why this was or wasn’t alerted">${svg('info')}</button></div>`;
  }
  function burstHTML(r) {
    const first = r[0], lastC = r[r.length - 1], key = first.key;
    const tags = [...new Set(r.flatMap((c) => c.tags))], evs = [...new Set(r.flatMap((c) => c.events))];
    const open = S.open.has(key);
    return `<div class="burst${open ? ' open' : ''}" data-key="${esc(key)}">
      <button class="row grp" data-burst="${esc(key)}" data-t="${lastC.at}" aria-label="Burst of ${r.length} clips">
        ${stillHTML(lastC, r.length, 'stack')}
        <span class="tx"><span class="t1">${eventIcons(evs)}${tags.length ? kindIcons(tags) : evs.length ? '' : svg('motion')}${r.length} clips</span>
        <span class="t2">${S.pick.size !== 1 ? `<span class="cn"><span class="cd" style="background:${camDot(first.cam)}"></span>${esc(cam[first.cam].short)}</span> · ` : ''}${at(first.at, lastC.until)} · ${kind(tags, r.every((c) => c.sched), evs)}</span></span>
        ${svg('chev', 'chev')}</button>
      <div class="kids" ${open ? '' : 'hidden'}>${r.slice().reverse().map((c) => rowHTML(c)).join('')}</div></div>`;
  }
  function ribbonHTML(d, i) {
    const bars = d.inDay.map((c) => {
      const l = Math.max(0, (c.start - d.a) / DAYMS * 100), r = Math.min(100, (c.end - d.a) / DAYMS * 100);
      return `<i style="left:${l}%;width:${Math.max(0, r - l)}%;background:${S.pick.size !== 1 ? camDot(c.cam) : 'var(--acc)'}"></i>`;
    }).join('');
    const fut = i === 0 ? `<span class="fut" style="left:${(Date.now() - d.a) / DAYMS * 100}%"></span>` : '';
    return `<div class="rib" data-a="${d.a}" aria-label="Day timeline">${bars}${fut}</div><div class="hl"><span>12a</span><span>6a</span><span>12p</span><span>6p</span><span>12a</span></div>`;
  }
  const hiddenOn = (i) => { const a = dayStart(i), b = dayStart(i - 1); return S.hidden.filter((c) => c.at >= a && c.at < b).length; };
  function daySection(i, d = dayUnits(i)) {
    const el = document.createElement('section');
    el.dataset.day = i;
    const n = d.inDay.length, hid = hiddenOn(i);
    const untg = !S.tags.size && (hid || S.showHidden) ? `<button class="untg" data-untagged>${S.showHidden ? 'Hide them again' : `+ ${hid} hidden by your settings`}</button>` : '';
    el.innerHTML = `<div class="dh"><div class="tt">${dayName(i)}<span>${n ? `${n} clip${n > 1 ? 's' : ''}` : S.tags.size ? `Nothing matching${i ? '' : ' yet'}` : i ? 'No clips' : 'No activity yet'}</span></div>${ribbonHTML(d, i)}${untg}</div>`
      + d.units.map((u) => u.length > 1 ? burstHTML(u) : rowHTML(u[0])).join('');
    el.querySelectorAll('[data-still]').forEach((s) => stillIO.observe(s));
    return el;
  }
  function flushQuiet() {
    if (!S.quiet) return;
    const q = S.quiet, el = document.createElement('div');
    el.className = 'quiet'; el.dataset.from = q.from; el.dataset.to = q.to;
    const title = q.from === q.to ? dayName(q.from) : `${wmd(dayStart(q.to))} – ${wmd(dayStart(q.from))}`;
    el.innerHTML = `<div class="dh"><div class="tt">${title}<span>${S.tags.size ? 'Nothing matching' : 'No clips'}</span></div>`
      + (q.untg ? `<button class="untg" data-untagged data-day="${q.from}">+ ${q.untg} hidden by your settings</button>` : '') + '</div>';
    feed.insertBefore(el, more); S.quiet = null;
  }
  // One render at a time. rebuild() bumps gen, so a render waiting on the network gives up.
  let rendering = null;
  function renderMore(upTo = 0) {
    rendering ||= doRender(upTo, S.gen).then((failed) => {
      rendering = null;
      const recheck = () => { moreIO.unobserve(more); moreIO.observe(more); }; // still near the bottom?
      failed ? setTimeout(recheck, 5000) : recheck();
      return failed;
    });
    return rendering;
  }
  // Days without a match aren't listed until the next match, so a long search says how far back it is (#83)
  const looked = () => S.quiet ? `${S.tags.size ? 'Nothing matching' : 'No clips'} back to ${md(dayStart(S.quiet.to))}. ` : '';
  async function doRender(upTo, gen) {
      try {
        let n = 0;
        while (S.next <= S.days && (n < 30 || S.next <= upTo)) {
          if (S.next > S.loaded) {
            more.className = 'end'; more.textContent = `${looked()}Loading…`;
            await loadOlder(upTo);
            if (gen !== S.gen) return;
          }
          const i = S.next++, d = dayUnits(i);
          if (i > 0 && !d.units.length) { const u = hiddenOn(i); S.quiet ? (S.quiet.to = i, S.quiet.untg += u) : (S.quiet = { from: i, to: i, untg: u }); continue; }
          flushQuiet();
          feed.insertBefore(daySection(i, d), more);
          n += d.units.length + 2;
        }
        more.className = ''; more.textContent = '';
        if (S.next > S.days) {
          flushQuiet(); more.className = 'end';
          more.textContent = `That's everything: the NVR keeps recordings back to ${md(S.oldest)}`;
        }
        markPlaying();
      } catch (e) {
        more.className = 'end'; more.textContent = `${looked()}Couldn't load older recordings (${errText(e)}). Retrying…`;
        return true;
      }
  }
  // What a camera saw at t: of the recordings running then, the moment that began nearest it. The recorder's
  // clock and Home Assistant's can be seconds apart.
  const momentAt = (ch, t) => [...S.byId.values()].filter((c) => c.cam === ch && !c.waiting && c.start - 10000 <= t && t <= c.end + 10000)
    .sort((a, b) => Math.abs(a.at - t) - Math.abs(b.at - t))[0];
  // An alert opened late (#26): its recording from that moment, or live view when there is none
  async function openMoment(ch, t) {
    const i = Math.max(0, dayIndex(t)), kept = i <= S.days, list = () => rebuild(kept ? i : 0);
    S.pick = new Set([ch]); pressChips();
    filter();
    let c = momentAt(ch, t), failed;
    if (!c) {
      const my = ++S.playSeq;
      vid.pause(); unload();
      S.view = { mode: 'clip', clip: { cam: ch, start: t, end: t, at: t, tags: [], events: [], said: [at(t)] }, t: 0, status: 'Finding the recording…' };
      draw(); list();
      try { // that day may not be loaded, and today's list can be half an hour old: ask the recorder itself
        const j = kept ? await api(`reolink/recordings?from=${iso(t)}&channels=${ch}&fresh=1`) : { recordings: [] };
        const got = j.recordings.map(toRec), starts = new Set(got.map((r) => r.start));
        for (const [k, r] of S.recs) if (r.cam === ch && starts.has(r.start)) S.recs.delete(k); // was listed while still recording
        for (const r of got) S.recs.set(r.id, r);
        takeDets(j);
      } catch (e) { failed = errText(e); }
      if (my !== S.playSeq) return; // something else was opened meanwhile
      filter();
      c = momentAt(ch, t);
    }
    if (c) playClip(c, t);
    else { goLive(ch); toast(failed ? `Couldn't look for the recording (${failed})` : Date.now() - t < FRESH ? "Its recording isn't ready yet" : `No recording from ${kept ? dayName(i) : wmd(t)}, ${at(t)}`, 6000); }
    const my = S.playSeq;
    await list();
    if (my !== S.playSeq) return;
    if (c) markPlaying(true); else scrollToTime(feed.querySelector(`section[data-day="${i}"]`), t);
  }
  async function rebuild(keepDay) {
    const gen = ++S.gen;
    await rendering;
    if (gen !== S.gen) return; // a newer rebuild has taken over
    filter();
    feed.querySelectorAll('section,.quiet').forEach((e) => e.remove());
    S.next = 0; S.quiet = null;
    feed.scrollTop = 0;
    await renderTo(keepDay || 0);
    if (keepDay) jumpToDay(keepDay);
  }
  async function renderTo(i) { // keep going until day i is on screen, even behind a render in flight
    let failed;
    do failed = await renderMore(i); while (S.next <= Math.min(i, S.days) && !failed);
  }
  // Views can be edited while the card is open, here or on another screen
  async function refreshViews() {
    const p = await api('reolink/prefs');
    if (JSON.stringify(p.views) === JSON.stringify(S.prefs?.views)) return;
    S.prefs = p;
    S.views = viewsFor(p.views, S.cams.map((c) => c.ch), (ch) => cam[ch].short);
    S.groups = groupsFor(p, S.views);
    drawFilters();
    await rebuild();
  }
  async function refreshToday() {
    S.asked = Date.now();
    const j = await api(`reolink/recordings?from=${iso(dayStart(0))}`);
    const sig = j.recordings.map((r) => r.id).join() + '|' + (j.detections || []).length + '|' + (j.alerts || []).length + '|' + Math.floor(Date.now() / (5 * MIN));
    if (sig === S.todaySig) return;
    S.todaySig = sig;
    const t0 = dayStart(0);
    for (const [k, c] of S.recs) if (c.start >= t0) S.recs.delete(k);
    for (const r of j.recordings) S.recs.set(r.id, toRec(r));
    takeDets(j);
    filter();
    const old = feed.querySelector('section[data-day="0"]');
    if (!old) return;
    old.querySelectorAll('[data-still]').forEach((x) => stillIO.unobserve(x));
    const h = old.offsetHeight, nu = daySection(0);
    old.replaceWith(nu);
    if (feed.scrollTop > 0) feed.scrollTop += nu.offsetHeight - h;
    markPlaying();
  }
  const moreIO = new IntersectionObserver((es) => { if (es[0].isIntersecting && S.next <= S.days) renderMore(); }, { root: feed, rootMargin: '600px' });

  function markPlaying(scroll) {
    feed.querySelectorAll('.row.on').forEach((e) => e.classList.remove('on'));
    if (S.view.mode !== 'clip') return;
    let el = feed.querySelector(`.row[data-play="${S.view.clip.key}"]`);
    if (!el) return;
    if (el.closest('.kids')?.hidden) el = el.closest('.burst').querySelector('.grp');
    el.classList.add('on');
    if (scroll) {
      const top = feedTop(el), pad = 76; // below the sticky day header
      if (top - pad < feed.scrollTop) feed.scrollTo({ top: top - pad, behavior: 'smooth' });
      else if (top + el.offsetHeight > feed.scrollTop + feed.clientHeight) feed.scrollTo({ top: top + el.offsetHeight - feed.clientHeight + 8, behavior: 'smooth' });
    }
  }
  const feedTop = (el) => el.getBoundingClientRect().top - feed.getBoundingClientRect().top + feed.scrollTop;
  function scrollToRow(el) {
    feed.scrollTo({ top: feedTop(el) - (feed.clientHeight - el.offsetHeight) / 2, behavior: 'smooth' });
    el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash');
  }
  function scrollToTime(section, t) {
    const rows = [...section?.querySelectorAll('.row:not(.kids .row)') || []];
    if (rows.length) scrollToRow(rows.reduce((b, x) => Math.abs(x.dataset.t - t) < Math.abs(b.dataset.t - t) ? x : b));
  }
  function jumpToDay(i) {
    const el = feed.querySelector(`section[data-day="${i}"]`)
      || [...feed.querySelectorAll('.quiet')].find((q) => +q.dataset.to <= i && i <= +q.dataset.from || +q.dataset.from <= i && i <= +q.dataset.to);
    if (el) { feed.scrollTop = feedTop(el); if (el.classList.contains('quiet')) scrollToRow(el); }
  }

  feed.addEventListener('click', (e) => {
    const rib = e.target.closest('.rib');
    if (rib) {
      const r = rib.getBoundingClientRect();
      return scrollToTime(rib.closest('section'), +rib.dataset.a + (e.clientX - r.left) / r.width * DAYMS);
    }
    const u = e.target.closest('[data-untagged]');
    if (u) { // stay on the day the user tapped, rather than jumping to the top
      S.showHidden = !S.showHidden;
      rebuild(+(u.dataset.day ?? u.closest('section')?.dataset.day ?? 0));
      return;
    }
    const b = e.target.closest('[data-burst]');
    if (b) {
      const w = b.closest('.burst'), k = w.dataset.key, kids = w.querySelector('.kids');
      kids.hidden = !kids.hidden; w.classList.toggle('open', !kids.hidden);
      kids.hidden ? S.open.delete(k) : S.open.add(k);
      markPlaying(); return;
    }
    const w = e.target.closest('[data-why]');
    if (w) return showWhy(S.byId.get(w.dataset.why));
    const p = e.target.closest('[data-play]');
    const c = p && S.byId.get(p.dataset.play);
    if (c) c.waiting ? openMoment(c.cam, c.at) : playClip(c);
  });
  // ---- why a moment was or wasn't alerted and described (#24)
  const winfo = $('#winfo');
  $('#wix').innerHTML = svg('x');
  $('#wix').addEventListener('click', () => { winfo.hidden = true; });
  winfo.addEventListener('click', (e) => { if (e.target === winfo) winfo.hidden = true; });
  function showWhy(c) {
    if (!c) return;
    $('#wit').textContent = `${kind(c.tags, c.sched, c.events)} · ${cam[c.cam].short} · ${at(c.at)}`;
    const groups = whyLines(c.notes || [], c.events, S.views);
    $('#wdl').innerHTML = !c.split
      ? '<dd>Home Assistant kept no person, car, animal or doorbell detection for this recording, so no alert was considered. The camera recorded it for motion or on its schedule.</dd>'
      : groups.length ? groups.map((g) => `<dt>${esc(g.view)}</dt>${g.lines.map((l) => `<dd>${esc(l)}</dd>`).join('')}`).join('')
        : '<dd>No reasons were saved for this moment: it came before the card started keeping them.</dd>';
    winfo.hidden = false;
  }

  // ---- player
  const grid = $('#grid'), single = $('#single'), vid = $('#vid'), liveImg = $('#liveimg'), liveBox = $('#live'), seekEl = $('#seek');
  let full = null; // the element in fullscreen, which always has sound
  $('#bprev').innerHTML = svg('prev');
  $('#bnext').innerHTML = svg('next');
  const picture = (ch) => { const e = cam[ch].entity; return e && host.hass.states[e]?.attributes.entity_picture; };

  // Chrome's own HLS player takes a still-downloading clip for a live broadcast and jumps around in it,
  // so only Apple's browser engine (which has no userAgentData) plays clips itself; the rest use hls.js.
  const nativeHls = vid.canPlayType('application/vnd.apple.mpegurl') && !navigator.userAgentData;
  let hlsLib, hls; // the library, fetched on the first clip; the clip it is playing
  const loadHls = () => hlsLib ??= new Promise((ok, no) => {
    const s = document.createElement('script');
    s.src = new URL('hls.min.js', import.meta.url);
    s.onload = () => ok(window.Hls); s.onerror = () => { hlsLib = null; no(new Error('player library missing')); };
    document.head.append(s);
  });
  function unload() { hls?.destroy(); hls = null; vid.removeAttribute('src'); vid.load(); }

  async function playClip(c, from = c?.at) {
    if (!c) return;
    const my = ++S.playSeq;
    parked = false; clearTimeout(kick);
    const off = Math.max(0, (from - c.start) / 1000 - 2); // from just before the moment (#48)
    S.view = { mode: 'clip', clip: c, t: off, status: 'Loading…' };
    unload();
    draw(); markPlaying(true);
    try {
      const { url } = await api('reolink/play?id=' + encodeURIComponent(c.id));
      if (my !== S.playSeq) return;
      // iPhone opens a still-downloading clip near its newest part, ignoring the playlist's start.
      vid.addEventListener('playing', () => {
        if (my !== S.playSeq) return;
        const s0 = vid.seekable.length ? vid.seekable.start(0) : 0, max = vid.seekable.length ? vid.seekable.end(vid.seekable.length - 1) : 0;
        if (Math.abs(vid.currentTime - s0 - off) > 1) vid.currentTime = Math.min(s0 + off, max);
      }, { once: true });
      if (nativeHls) vid.src = url;
      else {
        const Hls = await loadHls();
        if (my !== S.playSeq) return;
        hls = new Hls({ startPosition: off });
        hls.on(Hls.Events.ERROR, (_, d) => { if (d.fatal && my === S.playSeq) { S.view.status = "Couldn't play this recording"; draw(); } });
        hls.loadSource(url); hls.attachMedia(vid);
      }
      vid.muted = S.muted && full !== vid;
      vid.playbackRate = S.speed;
      await vid.play();
    } catch (e) {
      if (my !== S.playSeq) return;
      S.view.status = "Couldn't load this recording";
      toast(`Couldn't load this recording (${errText(e)})`);
    }
    draw();
  }
  function goLive(ch) {
    if (S.pick.size !== 1 || !S.pick.has(ch)) { S.pick = new Set([ch]); pressChips(); rebuild(); } // the chips show what's on screen
    ++S.playSeq; vid.pause(); unload(); S.view = { mode: 'live', cam: ch }; draw(); markPlaying(); }
  function showGrid() { ++S.playSeq; vid.pause(); unload(); S.view = { mode: 'grid' }; draw(); markPlaying(); }
  function step(dir) {
    const v = S.view;
    if (v.mode === 'live') { const mine = S.all.filter((c) => c.cam === v.cam && !c.waiting); return playClip(mine[mine.length - 1]); }
    const st = v.clip.at;
    const c = dir > 0 ? S.all.find((x) => x.at > st && !x.waiting) : S.all.findLast((x) => x.at < st && !x.waiting);
    if (c) playClip(c);
  }
  const skipBy = () => len(S.view.clip) > 600 ? 300 : 10;
  // A long event is still downloading from the NVR (~1 min per hour of video): only what's arrived can be
  // seeked to. Waiting at its end can wedge iPhone's player, so seeking back in restarts it (#23).
  let parked = false, warned = false, kick;
  function seek(t) {
    const r = vid.seekable, max = r.length ? r.end(r.length - 1) : 0;
    t = Math.max(0, t);
    if (t > max + 1) {
      if (!warned) toast(`Still loading: ${clock(max)} of ${clock(len(S.view.clip))} so far`);
      warned = S.seeking; parked = true; // one message per drag
    } else if (parked) { parked = false; restart(t); return draw(); }
    vid.currentTime = Math.min(t, max);
    draw();
  }
  function restart(t) {
    const my = S.playSeq;
    vid.currentTime = t; vid.play().catch(() => {});
    clearTimeout(kick);
    kick = setTimeout(() => { if (my === S.playSeq && !parked && vid.readyState < 3) reload(vid.currentTime); }, 2000);
  }
  function reload(t) { // the player still hasn't moved: load the clip again, from there
    if (hls) { hls.stopLoad(); hls.startLoad(t); vid.currentTime = t; }
    else { vid.addEventListener('loadedmetadata', () => { vid.currentTime = t; }, { once: true }); vid.src = vid.src; }
    vid.play().catch(() => {});
  }

  for (const ev of ['progress', 'durationchange']) vid.addEventListener(ev, () => { if (S.view.mode === 'clip') draw(); });
  vid.addEventListener('timeupdate', () => { if (S.view.mode === 'clip') { S.view.t = vid.currentTime; draw(); } });
  for (const ev of ['playing', 'pause', 'ended', 'waiting']) vid.addEventListener(ev, () => { if (S.view.mode === 'clip') { S.view.status = ev === 'waiting' ? 'Loading…' : ''; draw(); } });
  vid.addEventListener('error', () => { if (S.view.mode === 'clip' && vid.getAttribute('src')) { S.view.status = "Couldn't play this recording"; draw(); } });
  $('#bplay').onclick = () => { if (S.view.mode !== 'clip') return; vid.paused ? vid.play() : vid.pause(); };
  $('#bback').onclick = () => seek(vid.currentTime - skipBy());
  $('#bfwd').onclick = () => seek(vid.currentTime + skipBy());
  $('#bprev').onclick = () => { if (S.view.mode === 'clip' && vid.currentTime > 3) seek(0); else step(-1); };
  $('#bnext').onclick = () => step(1);
  $('#blive').onclick = () => { if (S.view.mode === 'clip') goLive(S.view.clip.cam); };
  $('#bspeed').onclick = () => { S.speed = { 1: 2, 2: 4, 4: 1 }[S.speed]; vid.playbackRate = S.speed; draw(); };
  seekEl.addEventListener('input', () => { S.seeking = true; seek(+seekEl.value); });
  seekEl.addEventListener('change', () => { S.seeking = false; warned = false; });
  // taps on the flag and its note box aren't taps on the video
  $('#video').addEventListener('click', (e) => {
    if (e.target.closest('#bflag, #fnote')) return;
    S.view.mode === 'live' ? $('#video').classList.remove('max') : $('#bplay').click();
  });
  $('#bfull').innerHTML = svg('full');
  // The live <video> sits inside HA's player, behind open shadow roots.
  const streamVideo = (n = liveBox) => { for (const c of [...(n.shadowRoot?.children || []), ...n.children]) { if (c.tagName === 'VIDEO' && c.readyState >= 2) return c; const v = streamVideo(c); if (v) return v; } };
  // iPhone fullscreens only a <video>, in its own player: a live view still on snapshots covers the page.
  // Sound is set before entering, inside the tap: iPhone may refuse it later.
  function enterFull() {
    const el = S.view.mode === 'clip' ? vid : $('#video'), sv = S.view.mode === 'live' && streamVideo();
    if (el.requestFullscreen) { full = el; applySound(); return el.requestFullscreen().catch(() => { full = null; applySound(); }); }
    const v = el === vid ? vid : sv;
    if (!v) return el.classList.add('max');
    full = v; applySound();
    if (v !== vid) v.addEventListener('webkitendfullscreen', endFull, { once: true });
    v.webkitEnterFullscreen();
  }
  const endFull = () => { full = null; applySound(); };
  $('#bfull').onclick = enterFull;
  for (const ev of ['fullscreenchange', 'webkitfullscreenchange']) document.addEventListener(ev, () => { full = document.fullscreenElement || document.webkitFullscreenElement || null; applySound(); });
  vid.addEventListener('webkitendfullscreen', endFull);
  // Turning a phone sideways opens the native player, as video apps do. It needs a video already playing.
  const sideways = matchMedia('(orientation: landscape) and (pointer: coarse)');
  sideways.addEventListener('change', () => {
    if (sideways.matches && !full && (S.view.mode === 'clip' ? !vid.paused : streamVideo())) enterFull();
  });

  // Sound: muted on every open and whenever the page is left; fullscreen always has it.
  function setMuted(v, m) {
    if (!v || v.muted === m) return;
    const going = !v.paused;
    v.muted = m;
    // iPhone may refuse sound without a fresh tap and pause the video: keep it playing, muted
    if (!m && going) v.play().catch(() => { v.muted = true; v.play().catch(() => {}); });
  }
  // HA's WebRTC player drops the audio track when it's created muted, as ours is (to autoplay):
  // put it back. Uses its private _peerConnection; if HA renames that, live is just silent.
  function withAudio(v) {
    const s = v?.srcObject, a = v?.getRootNode().host?._peerConnection?.getReceivers().find(r => r.track.kind === 'audio')?.track;
    if (s && a && !s.getAudioTracks().length) s.addTrack(a);
    return v;
  }
  function applySound() {
    const m = S.muted && !full;
    setMuted(vid, m); setMuted(withAudio(streamVideo()), m);
  }
  $('#bmute').onclick = () => { S.muted = !S.muted; applySound(); draw(); };
  const hush = () => { if (!S.muted) { S.muted = true; applySound(); draw(); } };
  document.addEventListener('visibilitychange', () => { if (document.hidden) hush(); });
  window.addEventListener('blur', hush);

  const setText = (el, s) => { if (el.textContent !== s) el.textContent = s; };
  function draw() {
    const v = S.view;
    grid.hidden = v.mode !== 'grid'; single.hidden = v.mode === 'grid';
    if (v.mode !== 'live') { $('#video').classList.remove('max'); liveBox.replaceChildren(); } // ends the stream
    if (v.mode === 'grid') return drawGrid();
    const isClip = v.mode === 'clip', c = v.clip, ch = isClip ? c.cam : v.cam;
    vid.hidden = !isClip;
    liveImg.hidden = isClip;
    if (!isClip && liveImg.dataset.cam !== String(ch)) { liveImg.dataset.cam = ch; liveImg.removeAttribute('src'); delete liveImg.dataset.busy; delete liveImg.dataset.shown; loadCam(liveImg, ch); }
    if (!isClip) drawStream(ch);
    setText($('#cap'), isClip ? (v.status || '') : picture(ch) ? '' : 'No live view for this camera');
    setText($('#vcam'), isClip ? `${cam[ch].name} · ${label(c)}` : cam[ch].name);
    drawFlag(isClip && c.id && c);
    $('#bspeed').hidden = !isClip;
    $('#blive').classList.toggle('red', !isClip); // red: watching live; grey: tap to go live
    $('#blive').setAttribute('aria-label', isClip ? 'Go live' : 'Live');
    setText($('#bspeed'), S.speed + '×');
    const L = isClip ? len(c) : 1;
    seekEl.disabled = !isClip; seekEl.max = L;
    if (!S.seeking) seekEl.value = isClip ? v.t : 1;
    const r = vid.seekable, got = isClip && r.length ? r.end(r.length - 1) : isClip ? 0 : L; // shaded: what has arrived
    seekEl.style.setProperty('--v', `${100 * seekEl.value / L}%`);
    seekEl.style.setProperty('--got', `${Math.min(100, 100 * got / L)}%`);
    setText($('#tel'), isClip ? clock(v.t) : '');
    setText($('#ttot'), isClip ? clock(L) : 'Live');
    const playing = isClip && !vid.paused;
    if ($('#bplay').dataset.s !== String(playing)) { $('#bplay').dataset.s = playing; $('#bplay').innerHTML = svg(playing ? 'pause' : 'play'); }
    $('#bplay').disabled = !isClip;
    const sk = isClip ? skipBy() : 10, u = sk >= 60 ? `${sk / 60}m` : `${sk}s`;
    setText($('#bback'), '−' + u); setText($('#bfwd'), '+' + u);
    $('#bback').disabled = $('#bfwd').disabled = !isClip;
    $('#bprev').setAttribute('aria-label', isClip ? 'Previous clip' : 'Latest recording');
    $('#bnext').disabled = !isClip;
    if ($('#bmute').dataset.s !== String(S.muted)) {
      $('#bmute').dataset.s = S.muted; $('#bmute').innerHTML = svg(S.muted ? 'mute' : 'snd');
      $('#bmute').setAttribute('aria-label', S.muted ? 'Unmute' : 'Mute');
    }
  }
  // HA's own player: WebRTC through go2rtc, else HLS. The snapshot underneath shows until it connects.
  // ha-camera-stream loads with HA's frontend, not on demand: without it, live stays snapshots.
  function drawStream(ch) {
    const st = cam[ch].entity && host.hass.states[cam[ch].entity];
    let s = liveBox.firstElementChild;
    if (!st || !customElements.get('ha-camera-stream')) return liveBox.replaceChildren();
    if (s?.dataset.cam !== String(ch)) {
      liveBox.replaceChildren(s = document.createElement('ha-camera-stream'));
      Object.assign(s, { muted: true, fitMode: 'contain' }); s.dataset.cam = ch;
    }
    s.hass = host.hass; s.stateObj = st;
  }
  function drawGrid() {
    const tiles = [...grid.children].filter((t) => !(t.hidden = S.pick.size > 0 && !S.pick.has(+t.dataset.cam)));
    const cols = tiles.length > 2 ? 2 : 1; // two 16:9 pictures fit the player best stacked
    grid.style.gridTemplate = `repeat(${Math.ceil(tiles.length / cols)}, 1fr) / repeat(${cols}, 1fr)`;
    for (const t of tiles) { const img = t.querySelector('img'); if (!img.getAttribute('src')) loadCam(img, +t.dataset.cam); }
  }
  // Camera pictures: entity_picture is a fresh snapshot each fetch; its token rotates every 5 min.
  function loadPic(img, p) {
    if (!p || Date.now() - (img.dataset.busy || 0) < 10000) return;
    img.dataset.busy = Date.now();
    img.src = p + (p.includes('?') ? '&' : '?') + 't=' + Date.now();
  }
  // The grid's pictures come from what the server holds in memory: at once, where the camera takes 2-4s.
  // A camera it doesn't hold (404) uses the camera's own picture for a minute before asking again.
  const noLatest = new Map();
  async function loadCam(img, ch) {
    if (Date.now() - (img.dataset.busy || 0) < 10000 || Date.now() - (img.dataset.shown || 0) < 3000) return;
    if (Date.now() - (noLatest.get(ch) || 0) > 60000) {
      img.dataset.busy = Date.now();
      try {
        const r = await host.hass.fetchWithAuth(`/api/reolink/latest/${ch}`);
        if (r.ok) {
          const old = img.getAttribute('src') || '';
          img.src = URL.createObjectURL(await r.blob());
          if (old.startsWith('blob:')) URL.revokeObjectURL(old);
          img.dataset.shown = Date.now();
          return;
        }
      } catch { /* the camera's own picture */ }
      noLatest.set(ch, Date.now()); delete img.dataset.busy;
    }
    loadPic(img, picture(ch));
  }
  const done = (e) => { if (e.target.tagName === 'IMG') delete e.target.dataset.busy; };
  for (const ev of ['load', 'error']) { grid.addEventListener(ev, done, true); liveImg.addEventListener(ev, done); }
  function tickPictures() {
    if (S.view.mode === 'grid') for (const t of grid.children) if (!t.hidden) loadCam(t.querySelector('img'), +t.dataset.cam);
    if (S.view.mode === 'live' && !liveBox.firstElementChild) loadCam(liveImg, S.view.cam);
    applySound(); // a live stream that just connected starts muted
  }

  // ---- cameras & filters
  const camsEl = $('#cams');
  function pressChips() { camsEl.querySelectorAll('.chip').forEach((x) => x.setAttribute('aria-pressed', x.dataset.cam === 'all' ? !S.pick.size : S.pick.has(+x.dataset.cam))); }
  // A tap picks just that camera (live); shift/ctrl/cmd-click toggles it for a multi-camera grid. All clears.
  camsEl.addEventListener('click', (e) => {
    const b = e.target.closest('[data-cam]'); if (!b) return;
    const ch = b.dataset.cam === 'all' ? null : +b.dataset.cam;
    if (ch === null) S.pick.clear();
    else if (e.shiftKey || e.ctrlKey || e.metaKey) S.pick.has(ch) ? S.pick.delete(ch) : S.pick.add(ch);
    else { S.pick.clear(); S.pick.add(ch); }
    pressChips();
    rebuild();
    S.pick.size === 1 ? goLive([...S.pick][0]) : showGrid();
  });
  grid.addEventListener('click', (e) => { const t = e.target.closest('[data-cam]'); if (t) goLive(+t.dataset.cam); });
  function drawFilters() {
    const el = $('#filters'), kinds = { person: 'People', vehicle: 'Cars', animal: 'Animals', doorbell: 'Rang the doorbell' };
    const chips = eventChips(S.views), ids = chips.flatMap((c) => c.ids);
    for (const t of S.tags) if (!kinds[t] && !ids.includes(t)) S.tags.delete(t);
    for (const c of chips) if (c.ids.some((x) => S.tags.has(x))) c.ids.forEach((x) => S.tags.add(x)); // a view added since
    el.querySelectorAll('[data-tag]:not([data-tag=""])').forEach((x) => x.remove());
    $('#kinds').insertAdjacentHTML('beforeend', [...Object.entries(kinds).map(([k, n]) => [k, n, emoji(EMOJI[k])]),
      ...chips.map((c) => [c.ids.join('|'), c.name, eventIcon(c.icon)])]
      .map(([k, n, icon]) => `<button class="chip" data-tag="${esc(k)}" aria-label="${esc(n)}" title="${esc(n)}">${icon}</button>`).join(''));
    pressKinds();
  }
  const picked = (x) => x.dataset.tag.split('|').some((t) => S.tags.has(t));
  const pressKinds = () => $('#filters').querySelectorAll('[data-tag]').forEach((x) => x.setAttribute('aria-pressed', x.dataset.tag ? picked(x) : !S.tags.size));
  $('#filters').addEventListener('click', (e) => {
    const b = e.target.closest('[data-tag]'); if (!b) return;
    const on = picked(b);
    if (!b.dataset.tag) S.tags.clear(); else for (const t of b.dataset.tag.split('|')) on ? S.tags.delete(t) : S.tags.add(t);
    pressKinds();
    rebuild();
  });
  const dateEl = $('#date'), bdate = $('#bdate');
  bdate.insertAdjacentHTML('afterbegin', svg('cal'));
  dateEl.addEventListener('change', async () => {
    if (!dateEl.value) return;
    const i = Math.min(S.days, Math.max(0, dayIndex(fromIso(dateEl.value))));
    await renderTo(i);
    jumpToDay(i);
  });

  let toastT;
  function toast(s, ms = 2400) { const t = $('#toast'); t.textContent = s; t.classList.add('show'); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove('show'), ms); }

  // ---- flag a clip that's wrong in any way (#22): admins only, like auto-tune; the integration refuses others too
  const bflag = $('#bflag'), fnote = $('#fnote'), fnin = $('#fnin');
  const F = new Map(); // clip key -> report ref, this session only: a repeat after a reload is merged by key later
  let noteFor = null; // the clip key the open note box belongs to
  bflag.innerHTML = svg('down'); $('#fnx').innerHTML = svg('x');
  function drawFlag(c) {
    const on = !!(c && host.hass.user?.is_admin);
    bflag.hidden = !on; $('#vcam').classList.toggle('fl', on);
    if (on) bflag.setAttribute('aria-pressed', F.has(c.key));
    if (!on || noteFor !== c.key) { fnote.hidden = true; noteFor = null; }
  }
  bflag.addEventListener('click', async () => {
    const c = S.view.clip;
    if (!c) return;
    if (F.has(c.key)) return F.get(c.key) && unflag(c.key); // null: the flag is still being saved
    F.set(c.key, null); drawFlag(c);
    try {
      const r = await host.hass.callApi('POST', 'reolink/report', { ch: c.cam, start: c.start, end: c.end, shown: label(c), said: c.said, tags: c.tags, at: vid.currentTime || S.view.t || 0 });
      F.set(c.key, r.ref);
      if (S.view.clip?.key === c.key) { noteFor = c.key; fnin.value = ''; fnote.hidden = false; }
      toast('Flagged for tuning');
    } catch (e) { F.delete(c.key); toast(`Couldn't flag it (${errText(e)})`); }
    draw();
  });
  fnote.addEventListener('submit', async (e) => {
    e.preventDefault();
    const ref = F.get(noteFor), note = fnin.value.trim();
    fnote.hidden = true; noteFor = null; fnin.blur();
    if (!note || !ref) return;
    try { await host.hass.callApi('POST', 'reolink/report', { ref, note }); toast('Note added'); } catch (err) { toast(`Couldn't add the note (${errText(err)})`); }
  });
  async function unflag(key) {
    const ref = F.get(key);
    F.delete(key); fnote.hidden = true; noteFor = null; draw();
    try { await host.hass.callApi('POST', 'reolink/report', { ref, undo: true }); toast('Flag removed'); }
    catch (e) { F.set(key, ref); draw(); toast(`Couldn't remove the flag (${errText(e)})`); }
  }
  $('#fnx').addEventListener('click', () => noteFor && F.get(noteFor) && unflag(noteFor));

  // ---- settings: one panel, a tab each. My feed (#24) is anyone's own; Auto-tune is admins' (below)
  const setEl = $('#settings'), tabsEl = setEl.querySelector('.tabs'), onTab = {};
  function showTab(t) {
    for (const b of tabsEl.children) {
      const on = b.dataset.tab === t;
      b.setAttribute('aria-selected', on);
      setEl.querySelector(`#${b.dataset.tab}`).hidden = !on;
      onTab[b.dataset.tab]?.(on && !setEl.hidden);
    }
  }
  tabsEl.addEventListener('click', (e) => { const b = e.target.closest('[data-tab]'); if (b) showTab(b.dataset.tab); });
  $('#bset').innerHTML = svg('tune'); $('#sclose').innerHTML = svg('x');
  $('#bset').addEventListener('click', () => {
    draft = S.groups.map((g) => ({ ...g, views: [...g.views], feed: [...g.feed], push: [...g.push], silence: [...g.silence], ...g.when ? { when: copyWhen(g.when) } : {} }));
    drawPrefs(); setEl.hidden = false; showTab('prefs');
  });
  $('#sclose').addEventListener('click', () => { closeInfo(); setEl.hidden = true; showTab('prefs'); });

  // My feed: each person's groups of views and the kinds of clip each shows, saved per Home Assistant user
  const plist = $('#plist');
  let draft = [];
  const ppal = $('#ppal');
  // From the palette a tile is copied into a group; in a group it moves, or its x takes it out.
  const tile = (key, inGroup) => { const v = S.views.find((x) => x.key === key); return `<div class="pcam" role="button" data-v="${esc(key)}" style="box-shadow:inset 3px 0 ${camDot(v.ch)},0 1px 3px #0003"`
    + ` title="${v.box ? `Part of ${esc(cam[v.ch].name)}'s picture. ` : ''}Tap for details, drag into a group">`
    + `${svg('grip', 'gr')}${svg(v.box ? 'part' : 'cam')}<span class="pn">${esc(cam[v.ch].short)}`
    + `${S.views.filter((x) => x.ch === v.ch).length > 1 ? `<small>${esc(v.name)}</small>` : ''}</span>`
    + `<button class="inf" data-info="${esc(key)}" aria-label="What ${esc(vname(v))} watches">${svg('info')}</button>`
    + (!inGroup && !draft.some((g) => g.views.includes(key)) ? '<span class="un" title="In no group: its clips don\'t show in your feed" aria-label="In no group">!</span>' : '')
    + (inGroup ? `<button class="rm" data-rm="${esc(key)}" aria-label="Take ${esc(vname(v))} out of this group">${svg('x')}</button>` : '') + '</div>'; };
  // Only what its views offer gets a row: kinds first, then boxes' events; scheduled recordings are any
  // camera's own view's, never a box's
  const rows = (g) => {
    const vs = S.views.filter((v) => g.views.includes(v.key)), has = [...new Set(vs.flatMap(offers))];
    return [...Object.keys(KINDS).filter((k) => k === 'sched' ? vs.some((v) => !v.box) : has.includes(k)), ...has.filter((k) => EVN.has(k))];
  };
  const kname = (k) => KINDS[k] || EVN.get(k) || k;
  function drawPrefs() {
    ppal.innerHTML = S.views.map((v) => tile(v.key, false)).join('');
    plist.innerHTML = draft.map((g, i) => `<div class="pg" data-g="${i}"><header>`
      + `<input value="${esc(g.name)}" aria-label="Group name" maxlength="40">`
      + (draft.length > 1 ? `<button class="pdel" data-del="${i}" aria-label="Remove group">${svg('x')}</button>` : '') + '</header>'
      + `<div class="pcams" data-g="${i}">${g.views.map((k) => tile(k, true)).join('') || '<span class="none">Drag views here from the top</span>'}</div>`
      + (rows(g).length ? '<table class="pk"><thead><tr><th></th><th>Show in feed</th><th>Push me</th></tr></thead><tbody>'
        + rows(g).map((k) => `<tr><td>${esc(kname(k))}</td>`
          + `<td><button class="ck" data-col="feed" data-kind="${esc(k)}" aria-pressed="${g.feed.includes(k)}" aria-label="Show ${esc(kname(k))} in feed"></button></td>`
          + `<td><button class="ck" data-col="push" data-kind="${esc(k)}" aria-pressed="${g.push.includes(k)}" aria-label="Push ${esc(kname(k))} to my phone"`
          + `${canPush(g).has(k) ? '' : ' disabled'}></button></td></tr>`).join('')
        + '</tbody></table>' : '')
      + hushes(g, S.views).map((h) => `<label class="phush"><button class="ck" data-hush="${esc(h.name)}" aria-pressed="${h.on}"></button>`
        + `Silence ${esc(h.name.toLowerCase())}${h.emoji ? ` ${esc(h.emoji)}` : ''}<small>When AI is sure it saw one, it doesn't alert or show in the feed</small></label>`).join('')
      + (canPush(g).size ? `<label class="phush"><button class="ck" data-falses aria-pressed="${!g.false_alarms}"></button>`
        + 'Silence false alarms<small>When AI is sure nothing was there, it doesn\'t alert. It still shows in the feed</small></label>' + when(g) : '')
      + (rows(g).some((k) => k !== 'sched' && !canPush(g).has(k)) ? '<div class="pnote">Greyed out: a view here isn\'t set up to send alerts yet.</div>' : '')
      + '</div>').join('')
      + `<button class="pnew" data-g="new">${svg('plus')}New group <small>tap, or drop a view here</small></button>`;
  }
  // When and how often a group pushes (#34), in the house's time; the integration keeps to the same numbers
  const busy = (n, m) => `Up to ${n} alerts, then quiet until ${m} minutes go by with nothing.`;
  const PACE = { all: ['Every alert', 'Every alert, however busy.'],
    fewer: ['Quieter when busy', busy(5, 10)], first: ['Quietest when busy', busy(2, 20)] };
  // How hard a group's alerts reach a phone (#59). A ring has its own, so turning the rest down can't mute it
  const LEVEL = { quiet: ['Quiet', 'No sound, and the screen stays dark.'],
    normal: ['Normal', 'Mute and Focus silence it.'],
    urgent: ['Urgent', 'Gets through Focus, but makes no sound when the phone is muted.'],
    critical: ['Critical', 'Sounds even when the phone is muted or in Focus. iPhone asks once to allow it.'] };
  const loud = (g, k, label) => `<label>${label}<select data-loud="${k}">${Object.entries(LEVEL).map(([v, [t]]) => `<option value="${v}"${g[k] === v ? ' selected' : ''}>${t}</option>`).join('')}</select></label>`
    + `<div class="pnote" data-lnote="${k}">${LEVEL[g[k]][1]}</div>`;
  const rings = (g) => g.push.includes('doorbell') && canPush(g).has('doorbell');
  const paceNote = (g) => PACE[g.pace || 'all'][1] + ((g.pace || 'all') !== 'all' && canPush(g).has('doorbell') ? " Doorbell rings aren't limited." : '');
  const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
  const DOW = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']; // the integration's 0 to 6
  const ALLWEEK = [0, 1, 2, 3, 4, 5, 6], HOURS = [7 * 60, 22 * 60];
  const line = (r, j) => `<div class="pline" data-r="${j}"><span class="pdays">`
    + DOW.map((d, n) => `<button data-day="${n}" aria-pressed="${r.days.includes(n)}" aria-label="${d}">${d[0]}</button>`).join('') + '</span>'
    + `<button class="pdel" data-unline aria-label="Remove these times">${svg('x')}</button>`
    + `<select data-span aria-label="Time of day"><option value="">All day</option><option value="set"${r.hours ? ' selected' : ''}>Between…</option></select>`
    + (r.hours ? `<span class="phr"><input type="time" data-h="0" value="${hhmm(r.hours[0])}" aria-label="From"> to <input type="time" data-h="1" value="${hhmm(r.hours[1])}" aria-label="To"></span>` : '')
    + '</div>';
  const when = (g) => '<div class="pwhen">'
    + `<label>Push<select data-sched><option value="">Any time</option><option value="set"${g.when ? ' selected' : ''}>On a schedule</option></select></label>`
    + (g.when ? g.when.map(line).join('') + (g.when.length < 7 ? '<button class="padd" data-addline>+ Add times</button>' : '') : '')
    + `<label>How often<select data-pace>${Object.entries(PACE).map(([k, [t]]) => `<option value="${k}"${g.pace === k ? ' selected' : ''}>${t}</option>`).join('')}</select></label>`
    + `<div class="pnote" data-pnote>${paceNote(g)}</div>`
    + loud(g, 'level', 'How loud') + (rings(g) ? loud(g, 'ring', 'Doorbell rings') : '') + '</div>';
  plist.addEventListener('change', (e) => {
    const t = e.target, pg = t.closest('.pg'); if (!pg) return;
    const g = draft[+pg.dataset.g], r = g.when?.[+t.closest('.pline')?.dataset.r];
    if (t.matches('[data-sched]')) { keepNames(); if (t.value) g.when = [{ days: [...ALLWEEK], hours: [...HOURS] }]; else delete g.when; drawPrefs(); }
    else if (t.matches('[data-span]')) { keepNames(); if (t.value) r.hours = [...HOURS]; else delete r.hours; drawPrefs(); }
    else if (t.matches('[data-pace]')) { g.pace = t.value; pg.querySelector('[data-pnote]').textContent = paceNote(g); }
    else if (t.matches('[data-loud]')) { const k = t.dataset.loud; g[k] = t.value; pg.querySelector(`[data-lnote="${k}"]`).textContent = LEVEL[t.value][1]; }
    else if (t.matches('[data-h]') && t.value) {
      const [h, m] = t.value.split(':').map(Number), i = +t.dataset.h, next = [...r.hours];
      next[i] = h * 60 + m;
      if (next[0] !== next[1]) r.hours = next; else t.value = hhmm(r.hours[i]); // the same time twice is no hours at all
    }
  });
  // Names are typed into inputs that aren't redrawn: read them back before anything redraws.
  const keepNames = () => plist.querySelectorAll('.pg header input').forEach((x, i) => { draft[i].name = x.value; });
  const newGroup = (views = []) => { draft.push({ name: `Group ${draft.length + 1}`, views, ...NEW_GROUP() }); };
  // A view alerts on what it covers, once the household's alert settings word it (the integration's views).
  const canPush = (g) => new Set(S.views.filter((v) => v.push && g.views.includes(v.key)).flatMap(offers));
  plist.addEventListener('click', (e) => {
    const k = e.target.closest('[data-kind]'), d = e.target.closest('[data-del]'), r = e.target.closest('[data-rm]'), hb = e.target.closest('[data-hush]'), fb = e.target.closest('[data-falses]');
    const day = e.target.closest('[data-day]'), unline = e.target.closest('[data-unline]'), add = e.target.closest('[data-addline]');
    const sg = draft[+e.target.closest('.pg')?.dataset.g], at = +e.target.closest('.pline')?.dataset.r;
    if (day) {
      const days = sg.when[at].days, n = +day.dataset.day;
      if (!days.includes(n)) days.push(n);
      else if (days.length > 1) days.splice(days.indexOf(n), 1); // a line with no days would never push
      day.setAttribute('aria-pressed', days.includes(n));
    } else if (unline) {
      keepNames(); sg.when.splice(at, 1);
      if (!sg.when.length) delete sg.when; // no lines left: any time, not never
      drawPrefs();
    } else if (add) {
      keepNames();
      const free = ALLWEEK.filter((n) => !sg.when.some((w) => w.days.includes(n)));
      sg.when.push({ days: free.length ? free : [...ALLWEEK], hours: [...HOURS] });
      drawPrefs();
    } else if (r) {
      keepNames();
      const g = draft[+r.closest('.pg').dataset.g];
      g.views = g.views.filter((x) => x !== r.dataset.rm);
      drawPrefs();
    } else if (hb) {
      const h = hushes(sg, S.views).find((x) => x.name === hb.dataset.hush);
      sg.silence = h.on ? sg.silence.filter((x) => !h.ids.includes(x)) : [...sg.silence, ...h.ids];
      hb.setAttribute('aria-pressed', !h.on);
    } else if (fb) {
      sg.false_alarms = !sg.false_alarms;
      fb.setAttribute('aria-pressed', !sg.false_alarms);
    } else if (k) {
      const f = draft[+k.closest('.pg').dataset.g][k.dataset.col], x = k.dataset.kind;
      f.includes(x) ? f.splice(f.indexOf(x), 1) : f.push(x);
      k.setAttribute('aria-pressed', f.includes(x));
      if (x === 'doorbell' && k.dataset.col === 'push') { keepNames(); drawPrefs(); } // shows or hides how loud rings are
    } else if (d) {
      keepNames();
      draft.splice(+d.dataset.del, 1); // its views stay in the palette
      drawPrefs();
    } else if (e.target.closest('.pnew')) {
      keepNames(); newGroup(); drawPrefs(); pscroll.scrollTop = pscroll.scrollHeight;
    }
  });
  // ---- view info (#43): what a view watches, from a tap on its tile
  const vinfo = $('#vinfo'), vimg = $('#vimg'), vbox = $('#vbox');
  const KEMOJI = { person: '🚶', vehicle: '🚗', animal: '🐕', doorbell: '🔔' };
  $('#vix').innerHTML = svg('x');
  let vinfoSeq = 0;
  const closeInfo = () => { vinfo.hidden = true; vinfoSeq++; if (vimg.src.startsWith('blob:')) URL.revokeObjectURL(vimg.src); vimg.removeAttribute('src'); };
  $('#vix').addEventListener('click', closeInfo);
  vinfo.addEventListener('click', (e) => { if (e.target === vinfo) closeInfo(); });
  async function showInfo(key) {
    const v = S.views.find((x) => x.key === key); if (!v) return;
    const c = cam[v.ch], my = ++vinfoSeq;
    $('#vit').textContent = vname(v);
    $('#vcamline').innerHTML = `<i style="background:${camDot(v.ch)}"></i>${esc(c.name)} camera · ${v.box ? 'part of its picture, outlined' : 'its whole picture'}`;
    const seen = v.kinds.map((k) => `${KEMOJI[k] ? `${KEMOJI[k]} ` : ''}${KINDS[k]}`).join(', ');
    const alerts = !v.push ? 'Not set up to send alerts yet.'
      : v.look === 'plain' ? 'In plain words, like “Person detected”.' : v.every_motion
        ? 'AI looks at every motion and says who or what it sees; that decides the alert, not the camera’s own guess.'
        : 'Described by AI: who or what, doing what.';
    // a box's events: each happens when the camera sees its kind and the outlined part changes, plus a yes if it asks
    const evs = (v.events || []).map((x) => `<li><b>${esc(x.name)}</b>: ${x.ask ? `${v.box ? 'and ' : ''}AI answers yes to “${esc(x.ask)}”` : 'nothing more to check'}</li>`).join('');
    $('#vdl').innerHTML = v.box
      ? `<dt>Events</dt><dd>When the camera sees ${seen.toLowerCase()} and something in the outlined part changes:<ul>${evs}</ul></dd>`
      : `<dt>Listens for</dt><dd>${seen}</dd><dt>Alerts</dt><dd>${alerts}</dd>`
        + (evs ? `<dt>Its own kinds</dt><dd>When the camera sees ${(v.events || []).map((x) => KINDS[x.from === 'visitor' ? 'doorbell' : x.from]?.toLowerCase()).filter((x, i, a) => a.indexOf(x) === i).join(' or ')}:<ul>${evs}</ul></dd>` : '');
    const b = v.box;
    vbox.hidden = !b;
    if (b) Object.assign(vbox.style, { left: `${b[0] * 100}%`, top: `${b[1] * 100}%`, width: `${(b[2] - b[0]) * 100}%`, height: `${(b[3] - b[1]) * 100}%` });
    $('#vnone').hidden = true; vimg.removeAttribute('src');
    vinfo.hidden = false;
    // the camera's newest frame, held in memory on the server: at once; else the camera's own picture
    let src = null;
    try { const r = await host.hass.fetchWithAuth(`/api/reolink/latest/${v.ch}`); if (r.ok) src = URL.createObjectURL(await r.blob()); } catch { /* fall back */ }
    if (my !== vinfoSeq) { if (src) URL.revokeObjectURL(src); return; }
    src ||= picture(v.ch);
    if (src) vimg.src = src; else $('#vnone').hidden = false;
  }
  vimg.addEventListener('load', () => { vimg.parentElement.style.aspectRatio = `${vimg.naturalWidth} / ${vimg.naturalHeight}`; });
  vimg.addEventListener('error', () => { if (!vinfo.hidden && vimg.getAttribute('src')) $('#vnone').hidden = false; });

  // Pointer events rather than HTML drag-and-drop, which phones don't do. A tile lifts once the finger
  // moves; let go before that and it was a tap, which opens the view's info.
  let drag = null, press = null, edge = 0, edgeRaf = 0, lastPt = null;
  const pscroll = $('#pscroll');
  function edgeScroll() {
    if (!drag || !edge) { edgeRaf = 0; return; }
    pscroll.scrollTop += edge;
    moveDrag(lastPt);
    edgeRaf = requestAnimationFrame(edgeScroll);
  }
  function moveDrag(e) {
    if (press && Math.hypot(e.clientX - press.x, e.clientY - press.y) > 6) { const p = press; press = null; lift(p.c, e); }
    if (!drag) return;
    lastPt = { clientX: e.clientX, clientY: e.clientY };
    const b = pscroll.getBoundingClientRect(), zone = 64;
    edge = e.clientY > b.bottom - zone ? Math.ceil((e.clientY - b.bottom + zone) / 4)
      : e.clientY < b.top + zone ? -Math.ceil((b.top + zone - e.clientY) / 4) : 0;
    if (edge && !edgeRaf) edgeRaf = requestAnimationFrame(edgeScroll);
    drag.ghost.style.left = `${e.clientX}px`; drag.ghost.style.top = `${e.clientY}px`;
    const at = root.elementFromPoint(e.clientX, e.clientY);
    const over = at?.closest('.pnew') || at?.closest('.pg')?.querySelector('.pcams') || null;
    if (over !== drag.over) { drag.over?.classList.remove('over'); over?.classList.add('over'); drag.over = over; }
  }
  function endDrag(e) {
    if (press) { const { c } = press; press = null; if (e.type === 'pointerup') showInfo(c.dataset.v); return; }
    if (!drag) return;
    const { key, ghost, over, c, from } = drag; drag = null;
    ghost.remove(); c.classList.remove('lift'); over?.classList.remove('over');
    if (!over) return;
    keepNames();
    if (from !== null) draft[from].views = draft[from].views.filter((x) => x !== key);
    if (over.dataset.g === 'new') newGroup([key]);
    else if (!draft[+over.dataset.g].views.includes(key)) draft[+over.dataset.g].views.push(key);
    drawPrefs();
  }
  function startDrag(e) {
    const c = e.target.closest('.pcam'); if (!c || e.target.closest('[data-rm]')) return;
    e.preventDefault();
    press = { c, x: e.clientX, y: e.clientY };
    c.setPointerCapture(e.pointerId);
  }
  function lift(c, e) {
    const ghost = c.cloneNode(true); ghost.id = 'pghost'; setEl.append(ghost);
    const g = c.closest('.pg');
    drag = { c, key: c.dataset.v, ghost, over: null, from: g ? +g.dataset.g : null };
    c.classList.add('lift');
  }
  for (const el of [ppal, plist]) {
    el.addEventListener('pointerdown', startDrag);
    el.addEventListener('pointermove', moveDrag);
    el.addEventListener('pointerup', endDrag);
    el.addEventListener('pointercancel', endDrag);
  }
  $('#psave').addEventListener('click', async () => {
    keepNames();
    const b = $('#psave'); b.disabled = true;
    try {
      S.prefs = await host.hass.callApi('POST', 'reolink/prefs', { groups: draft.map((g) => withHush(g, S.views)) });
      S.groups = groupsFor(S.prefs, S.views);
      setEl.hidden = true; S.showHidden = false;
      await rebuild();
      toast('Saved');
    } catch (e) { toast(`Couldn't save (${errText(e)})`); } finally { b.disabled = false; }
  });

  // ---- auto-tune (#3, standing since #19): admins only; the integration refuses everyone else too
  const tlist = $('#tlist');
  const TMODES = { person: 'People', vehicle: 'Cars', animal: 'Animals', motion: 'Motion' };
  const T = { cams: [], timer: null };
  const WHY = { over: 'false alarms over budget', quiet: 'a quiet week' };
  const tstat = (m) => {
    if (m.budget == null) return `${m.now}% · not tuned`;
    const l = m.last, last = l ? ` · ${l.to > l.from ? 'up' : 'down'} from ${l.from}% ${md(Date.parse(l.at))}, ${WHY[l.why]}` : '';
    return `${m.now}% · ${m.month} of ${m.budget} false alarms this month${last}`;
  };
  function drawTune() {
    tlist.innerHTML = T.cams.map((c) => `<div class="tc"><h3>${esc(c.name)}</h3>`
      + Object.entries(c.modes).filter(([k, m]) => k !== 'motion' || m.budget != null).map(([k, m]) => `<div class="tm"><span class="nm">${TMODES[k]}</span><span class="st">${esc(tstat(m))}</span></div>`).join('')
      + '</div>').join('') || '<div class="end">No camera here can be tuned.</div>';
  }
  async function loadTune() {
    T.cams = (await api('reolink/tuning')).cameras;
    drawTune();
  }
  // Describing (#46): the house's switch, caps and price, as lines in the same settings file
  const dbody = $('#dbody'), D = { v: null };
  const EVERY = [[0, 'No wait'], [30, '30 seconds'], [60, '1 minute'], [120, '2 minutes'], [300, '5 minutes'], [600, '10 minutes']];
  const PRICING = 'https://ai.google.dev/gemini-api/docs/pricing#gemini-decision';
  const money = (x) => `$${x < 10 ? x.toFixed(2) : Math.round(x)}`;
  const dayCost = (d) => (d ? `${money(d.cost)} (${d.calls.toLocaleString()} checks)` : 'not counted');
  const costLine = (u) => `Yesterday: ${dayCost(u.yesterday)}<br>Today so far: ${dayCost(u.today)}<br>`
    + (u.month == null ? 'Monthly estimate: after a full day of counting' : `Monthly estimate: about ${money(u.month)}, from the last ${u.days === 1 ? 'full day' : `${u.days} full days`}`);
  // what one description costs on average, and so the most a month at the daily limit could
  const capLine = (v) => (v.usage.each == null ? '' : ` Each costs about $${v.usage.each.toPrecision(2)}, so the limit caps a month at about ${money(v.usage.each * v.daily_limit * 30)} (an estimate: costs vary with the pictures).`);
  function drawDesc() {
    const v = D.v, every = EVERY.some(([s]) => s === v.cooldown) ? EVERY : [...EVERY, [v.cooldown, `${v.cooldown} seconds`]];
    const off = v.describing ? '' : ' off', dis = v.describing ? '' : ' disabled';
    dbody.innerHTML = `<div class="drow"><label><span>Enable descriptions and auto-tune</span><input type="checkbox" data-k="describing"${v.describing ? ' checked' : ''}></label>`
      + `<p>${v.describing ? costLine(v.usage) : 'Basic alerts only. Alerts that watch part of a picture, and auto-tune, are paused.'}</p></div>`
      + `<div class="drow${off}"><label><span>Daily description limit</span><input type="number" min="0" step="1" data-k="daily_limit" value="${v.daily_limit}"${dis}></label>`
      + `<p>${v.today} used today. After that, basic alerts until tomorrow.${capLine(v)}</p></div>`
      + `<div class="drow"><label><span>A camera alerts again after it’s been quiet for</span><select data-k="cooldown">${every.map(([s, t]) => `<option value="${s}"${s === v.cooldown ? ' selected' : ''}>${t}</option>`).join('')}</select></label>`
      + '<p>Each kind on its own: until then, more people (or cars, or animals) are the same visit, with no new alert. Doorbell rings always alert.</p></div>'
      + `<div class="drow${off}"><label><span>Price per million tokens</span>$<input type="number" min="0" step="0.01" data-k="price_per_million" value="${v.price_per_million}"${dis}></label>`
      + `<p>For the estimate above (<a href="${PRICING}" target="_blank" rel="noopener">check Gemini pricing</a>).</p></div>`;
  }
  async function loadDesc() {
    dbody.innerHTML = '<div class="end">Loading…</div>';
    try { D.v = await api('reolink/describing'); drawDesc(); } catch (e) { dbody.innerHTML = `<div class="end">Couldn't load (${esc(errText(e))}).</div>`; }
  }
  dbody.addEventListener('change', (e) => {
    const t = e.target, k = t.dataset.k; if (!k || !D.v) return;
    D.v[k] = t.type === 'checkbox' ? t.checked : Number(t.value);
    if (k === 'describing' || k === 'daily_limit') drawDesc();
  });
  $('#dsave').addEventListener('click', async () => {
    if (!D.v) return;
    const b = $('#dsave'); b.disabled = true;
    try {
      const { describing, daily_limit, cooldown, price_per_million } = D.v;
      const r = await host.hass.fetchWithAuth('/api/reolink/describing', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ describing, daily_limit, cooldown, price_per_million }) });
      const body = await r.json().catch(() => ({}));
      if (r.status === 400 && body.errors) { toast(`Not saved: ${body.errors[0]}`); return; }
      if (!r.ok) throw new Error(`${r.status}`);
      A.saved = null; // Views setup reloads the file it changed
      toast('Saved: alerts pick it up in a few seconds');
      await loadDesc();
    } catch (e) { toast(`Couldn't save (${errText(e)})`); } finally { b.disabled = false; }
  });

  // Views setup (#42): the alert settings file as text, checked by the integration before it's saved
  const aedit = $('#aedit'), aerr = $('#aerr'), A = { saved: null };
  const aErrors = (list) => {
    aerr.hidden = !list;
    aerr.innerHTML = list ? `Not saved:<ul>${list.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : '';
  };
  async function loadAdmin() {
    if (A.saved !== null && aedit.value !== A.saved) return; // keep an unsaved edit
    aedit.value = 'Loading…'; aedit.disabled = true;
    try { A.saved = (await api('reolink/alert-settings')).text; aedit.value = A.saved; aedit.disabled = false; } catch (e) { aedit.value = `Couldn't load the settings (${errText(e)}).`; }
  }
  $('#arevert').addEventListener('click', () => { if (A.saved !== null) { aedit.value = A.saved; aErrors(null); } });
  $('#asave').addEventListener('click', async () => {
    const b = $('#asave'); b.disabled = true;
    try {
      const r = await host.hass.fetchWithAuth('/api/reolink/alert-settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: aedit.value }) });
      const body = await r.json().catch(() => ({}));
      if (r.status === 400 && body.errors) { aErrors(body.errors); return; }
      if (!r.ok) throw new Error(`${r.status}`);
      A.saved = aedit.value; aErrors(null);
      refreshViews().catch(() => {});
      toast('Saved: alerts pick it up in a few seconds');
    } catch (e) { toast(`Couldn't save (${errText(e)})`); } finally { b.disabled = false; }
  });
  aedit.addEventListener('keydown', (e) => {
    if (e.key !== 'Tab') return; // indent rather than leave the box
    e.preventDefault(); aedit.setRangeText('  ', aedit.selectionStart, aedit.selectionEnd, 'end');
  });

  if (host.hass.user?.is_admin) {
    tabsEl.querySelector('[data-tab=tune]').hidden = false;
    tabsEl.querySelector('[data-tab=admin]').hidden = false;
    tabsEl.querySelector('[data-tab=desc]').hidden = false;
    onTab.admin = (on) => { if (on) loadAdmin(); };
    onTab.desc = (on) => { if (on) loadDesc(); };
    onTab.tune = (on) => {
      if (!on) { clearInterval(T.timer); T.timer = null; return; }
      tlist.innerHTML = '<div class="end">Loading…</div>';
      loadTune().catch((e) => { tlist.innerHTML = `<div class="end">Couldn't load tuning (${esc(errText(e))}).</div>`; });
      T.timer ??= setInterval(() => { if (!document.hidden) loadTune().catch(() => {}); }, 60000);
    };
  }

  // ---- start: today first, then the cameras and how far back the NVR goes
  (async () => {
    $('#cap').textContent = '';
    more.className = 'end'; more.textContent = 'Loading…';
    let j;
    const prefs = api('reolink/prefs').catch(() => null); // an older integration has none: everything shows
    S.asked = Date.now();
    try { j = await fetchDays(0, 0); } catch (e) { more.textContent = `Couldn't reach the cameras (${errText(e)}).`; return; }
    const ents = host.hass.entities || {}, devs = host.hass.devices || {};
    for (const c of j.cameras) {
      const name = c.name;
      const found = Object.keys(host.hass.states).filter((e) => e.startsWith('camera.') && ents[e]?.platform === 'reolink' && devs[ents[e]?.device_id]?.name === name);
      cam[c.ch] = {
        name, short: config.names?.[c.ch] ?? name.replace(' and ', ' & ').replace(/ space$/, ''),
        entity: config.entities?.[c.ch] ?? (found.find((e) => e.endsWith('_fluent')) || found[0]),
      };
    }
    S.cams = j.cameras;
    S.prefs = await prefs;
    S.views = viewsFor(S.prefs?.views, S.cams.map((c) => c.ch), (ch) => cam[ch].short);
    drawFilters();
    S.groups = groupsFor(S.prefs, S.views);
    const oldest = Math.min(...j.cameras.map((c) => c.oldest ? fromIso(c.oldest) : Date.now()));
    S.oldest = oldest; S.days = dayIndex(oldest); S.t0 = dayStart(0);
    for (const r of j.recordings) S.recs.set(r.id, toRec(r));
    takeDets(j);
    S.loaded = 0;
    camsEl.innerHTML = `<button class="chip" data-cam="all" aria-pressed="true">All</button>`
      + S.cams.map((c) => `<button class="chip" data-cam="${c.ch}" aria-label="${esc(cam[c.ch].name)}" style="box-shadow:inset 0 -3px ${camDot(c.ch)}">${esc(cam[c.ch].short)}</button>`).join('');
    grid.innerHTML = S.cams.map((c) => `<button class="tile" data-cam="${c.ch}" aria-label="${esc(cam[c.ch].name)} live"><img alt=""><span class="nm">${esc(cam[c.ch].name)}</span><span class="lv">LIVE</span></button>`).join('');
    dateEl.min = iso(oldest); dateEl.max = iso(Date.now());
    moreIO.observe(more);
    let ticks = 0, timer = null;
    // Past midnight, days count from a new today. A phone may have slept through hours of the days before it,
    // so those are asked for again.
    const newDay = () => {
      if (dayStart(0) === S.t0) return false;
      S.t0 = dayStart(0); S.days = dayIndex(S.oldest); S.loaded = 0; S.todaySig = null; dateEl.max = iso(Date.now());
      return true;
    };
    const tick = () => {
      if (document.hidden) return;
      tickPictures();
      if (newDay()) rebuild().then(refreshToday).catch(() => {});
      else if (++ticks % 15 === 0) refreshViews().catch(() => {}).then(refreshToday).catch(() => {}); // every 30 s
    };
    // Alert pushes link here with ?live=<camera entity>&at=<epoch seconds>; location-changed covers an app already open.
    const openLinked = () => {
      const u = new URL(location.href), e = u.searchParams.get('live'), t = +u.searchParams.get('at') * 1000;
      if (!e) return;
      u.searchParams.delete('live'); u.searchParams.delete('at'); history.replaceState(history.state, '', u);
      const c = S.cams.find((c) => cam[c.ch].entity === e);
      if (!c) return;
      if (!t || Date.now() - t < FRESH) {
        goLive(c.ch);
        if (Date.now() - S.asked > 3000) refreshToday().catch(() => {}); // already open: its list may be from before the alert
        return;
      }
      newDay();
      openMoment(c.ch, t);
    };
    host._timers = {
      start() { timer ??= setInterval(tick, 2000); addEventListener('location-changed', openLinked); openLinked(); },
      stop() { clearInterval(timer); timer = null; removeEventListener('location-changed', openLinked); },
    };
    const listed = rebuild(); // an alert's link starts its own instead
    if (host.isConnected) host._timers.start(); // may open an alert's link
    draw(); // pictures are asked for before older recordings, which can take seconds (#74)
    await listed;
  })();
}

customElements.define('camera-card', CameraCard);
window.customCards = window.customCards || [];
window.customCards.push({ type: 'camera-card', name: 'Camera card', description: 'Recordings and live view for the Reolink NVR' });
console.info(`camera-card ${VERSION}`);
