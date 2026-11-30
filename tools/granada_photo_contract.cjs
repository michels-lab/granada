'use strict';
// Trusted, fixed verifier. Candidate is passed on stdin, never require()d.
// VM + Node permissions are defense in depth, not an OS sandbox.
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(0, 'utf8');
if (!source || Buffer.byteLength(source) > 6000) process.exit(2);
const setup = `
const m = {gradientStops:[{offset:0,color:'#123456'},{offset:0.3,color:'#ff0000'},{offset:1,color:'#ffffff'}], minValue:-12.5,maxValue:0,units:'K',time:0,axesImage:{width:200,height:100}};
const all = {showLegend:true,showTime:true,showAxes:true};
function context(w=1920,h=1080){
  const calls=[];
  const c={canvas:{width:w,height:h},calls};
  for(const n of ['save','restore','setTransform','fillRect','fillText','drawImage','strokeRect']) c[n]=(...a)=>calls.push([n,...a]);
  c.measureText=t=>({width:t.length*10});
  c.createLinearGradient=(...a)=>{calls.push(['gradient',...a]);return {addColorStop:(o,color)=>{if(color==='invalid')throw Error('bad color');calls.push(['stop',o,color]);}}};
  return c;
}
const events=(c,n)=>c.calls.filter(x=>x[0]===n);
const labels=c=>events(c,'fillText').map(x=>x[1]);
const eq=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
const draw=module.exports.drawPhotoAnnotations;
`;
const checks = [
 ['exports', "typeof draw==='function'"],
 ['default-off', "(()=>{for(const o of [{},{showLegend:false,showTime:false,showAxes:false}]){const c=context();draw(c,m,o);if(c.calls.length)return false;}return true;})()"],
 ['independent-options', "(()=>{for(let i=0;i<8;i++){const c=context();draw(c,m,{showLegend:!!(i&1),showTime:!!(i&2),showAxes:!!(i&4)});if(events(c,'gradient').length!==+(!!(i&1))||labels(c).includes('t = 0 s')!==!!(i&2)||events(c,'drawImage').length!==+(!!(i&4)))return false;}return true;})()"],
 ['gradient-limits-units', "(()=>{const c=context();draw(c,m,all);return eq(events(c,'stop'),m.gradientStops.map(p=>['stop',p.offset,p.color]))&&['-12.5','0','K'].every(x=>labels(c).includes(x));})()"],
 ['fractional-time', "(()=>{const c=context();draw(c,{...m,time:20.125},{showTime:true});return labels(c).includes('t = 20.125 s');})()"],
 ['missing-time', "(()=>{for(const time of [undefined,null,NaN,Infinity,'20']){const c=context();draw(c,{...m,time},{showTime:true});if(labels(c).length)return false;}return true;})()"],
 ['invalid-legend', "(()=>{for(const p of [{minValue:undefined},{maxValue:NaN},{minValue:1,maxValue:0},{gradientStops:[]},{gradientStops:[{offset:0,color:'red'},{offset:0.5,color:'blue'}]},{gradientStops:[{offset:0,color:'red'},{offset:1,color:'invalid'}]}]){const c=context();draw(c,{...m,...p},{showLegend:true});if(events(c,'fillRect').length)return false;}return true;})()"],
 ['invalid-axes', "(()=>{for(const axesImage of [null,{width:0,height:3},{}]){const c=context();draw(c,{...m,axesImage},{showAxes:true});if(events(c,'drawImage').length)return false;}return true;})()"],
 ['axes-aspect-and-separation', "(()=>{for(const [w,h] of [[1920,1080],[3840,2160],[1080,1920]]){const c=context(w,h);draw(c,m,all);const a=events(c,'drawImage')[0];if(!a)return false;const [,im,x,y,aw,ah]=a;if(im!==m.axesImage||aw/ah!==2||x<0||y<0||x+aw>w||y+ah>h)return false;for(const [,px,py,pw,ph] of events(c,'fillRect'))if(!(px+pw<=x||x+aw<=px||py+ph<=y||y+ah<=py))return false;}return true;})()"],
 ['hd-proportional', "(()=>{const a=context(),b=context(3840,2160);draw(a,m,all);draw(b,m,all);return a.canvas.width===1920&&b.canvas.width===3840&&events(b,'drawImage')[0][4]===2*events(a,'drawImage')[0][4]&&events(b,'fillRect')[0][4]===2*events(a,'fillRect')[0][4];})()"],
 ['restore-on-error', "(()=>{const c=context();c.drawImage=()=>{throw Error('test failure');};let caught=false;try{draw(c,m,all);}catch(e){caught=true;}return caught&&events(c,'save').length===1&&events(c,'restore').length===1;})()"]
];
function realm(browser=false){
 const c=vm.createContext(Object.create(null),{codeGeneration:{strings:false,wasm:false},microtaskMode:'afterEvaluate'});
 vm.runInContext(browser?'globalThis.window = {};':'globalThis.module = {exports:{}};',c,{timeout:500});
 vm.runInContext(source,c,{timeout:500});
 return c;
}
// Separate parse/load failures from assertion failures. Do not expose
// arbitrary exception messages or evaluate error-object properties.
try { new vm.Script(source); } catch { console.log('FAIL source-syntax'); process.exit(1); }
try { realm(); } catch { console.log('FAIL commonjs-load'); process.exit(1); }
const failed=[];
try {if(vm.runInContext("typeof window.FoamLensPhotoAnnotations.drawPhotoAnnotations === 'function'",realm(true),{timeout:500})!==true)failed.push('browser-export');}catch{failed.push('browser-export');}
for(const [name,expr] of checks){
 try{const c=realm(); if(vm.runInContext('(()=>{'+setup+'\nreturn ('+expr+');})()',c,{timeout:500})!==true)failed.push(name);}catch{failed.push(name);}
}
if(failed.length){console.log('FAIL '+failed.join(','));process.exitCode=1;}else console.log('PASS 12/12');
