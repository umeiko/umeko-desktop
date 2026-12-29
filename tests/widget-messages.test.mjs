import test from 'node:test';
import assert from 'node:assert/strict';
import {createWidgetMessages, scheduledWakeView, widgetMessageView} from '../runtime/widget-messages.mjs';
const update=(suffix='a')=>({id:suffix.repeat(32),widgetId:'sample',name:'Sample',requestId:'request-one',message:'result ready',data:{count:3},wake:true});

test('Widget push uses native steering, preserves structured data and correlates delivery',async()=>{
  const sent=[],events=[];
  const session={isStreaming:true,async sendCustomMessage(message,options){sent.push({message,options});}};
  const channel=createWidgetMessages({getSession:()=>session,emit:event=>events.push(event)});
  await channel.deliver(update());
  assert.deepEqual(sent[0].options,{deliverAs:'steer',triggerTurn:true});
  assert.equal(sent[0].message.customType,'umeko-widget-update');
  assert.deepEqual(sent[0].message.details.data,{count:3});
  assert.equal(events.at(-1).status,'queued');
  channel.observe({type:'message_start',message:{role:'custom',...sent[0].message}});
  assert.equal(events.at(-1).status,'delivered');
  await channel.deliver(update());assert.equal(sent.length,1);
});

test('timer wake-ups project only the delivered prompt and retain native steering', async () => {
  const sent = [];
  const channel = createWidgetMessages({getSession: () => ({
    async sendCustomMessage(message) { sent.push(message); }
  }), emit: () => {}});
  await channel.deliver({...update('a'), widgetId:'scheduled-tasks', message:'Check progress',
    data:{timerRunId:'a'.repeat(32)}});
  await channel.deliver({...update('b'), widgetId:'global-agents',
    data:{timerRunId:'a'.repeat(32), task:'Check linked progress'}});
  await channel.deliver({...update('c'), data:{timerRunId:'a'.repeat(32)}});
  assert.equal(sent[0].customType, 'umeko-widget-update');
  assert.deepEqual(scheduledWakeView(sent[0]), {role:'user', text:'Check progress', scheduledWake:true, timestamp:undefined});
  assert.equal(scheduledWakeView(sent[1]).text, 'Check linked progress');
  assert.equal(scheduledWakeView(sent[2]), null);
});

test('project only the sender and visible message for desktop chat deliveries', () => {
  const project = (widgetId,data) => widgetMessageView({customType:'umeko-widget-update',details:{widgetId,data}});
  assert.equal(project('sample', {groupChat:true,text:'hidden'}), null);
  assert.equal(project('global-agents', {task:'unrelated'}), null);
  const group = project('session-group', {groupChat:true,author:'agent:one',sender:'A',text:'Hello',files:[{name:'a.txt',path:'/private'}]});
  assert.deepEqual(group.origin, {kind:'group',id:'agent:one',name:'A'});
  assert.equal(group.text,'Hello\na.txt');
  const bus = {bridgeRequestId:'req',source:'session:s',target:'agent:a',task:'question',result:'answer'};
  assert.equal(project('global-agents',bus).text,'question');
  const current = {requestId:'new', source:'session:s', target:'agent:a', task:'question', result:'answer'};
  assert.equal(project('global-agents',{...current,status:'queued'}).text, 'question');
  const answer = project('global-agents',{...current,status:'completed',sender:'Agent A'});
  assert.equal(answer.text, 'answer');
  assert.deepEqual(answer.origin, {kind:'agent',id:'agent:a',name:'Agent A'});
  assert.equal(project('session-message',{source:'s',text:'test'}).origin.kind,'session');
});

test('passive updates do not wake the model and failures have explicit receipts',async()=>{
  const sent=[],events=[];let fail=false;
  const channel=createWidgetMessages({getSession:()=>({async sendCustomMessage(message,options){if(fail)throw new Error('transport closed');sent.push(options);}}),emit:event=>events.push(event)});
  await channel.deliver({...update('b'),wake:false});assert.equal(sent[0].triggerTurn,false);
  fail=true;await assert.rejects(channel.deliver(update('c')),/transport closed/);
  assert.equal(events.at(-1).status,'failed');assert.match(events.at(-1).error,/transport closed/);
  await assert.rejects(channel.deliver({...update('d'),message:''}),/Invalid Widget/);
  assert.equal(sent.length,1);
  fail=false;
  await channel.deliver(update('c'));
  assert.equal(sent.length,2);
  channel.cancelPending();
  assert.equal(events.at(-1).status,'cancelled');
  await channel.deliver(update('c'));
  assert.equal(sent.length,3);
});

import {createLoopReview} from '../runtime/widget-messages.mjs';
test('loop boundaries await snapshots, correlate replies, and include cancellation',async()=>{
  const handlers={},events=[];
  const review=createLoopReview({emit:event=>events.push(event),timeoutMs:1000});
  review.extension({on:(name,handler)=>handlers[name]=handler});
  let started=false;
  const start=handlers.agent_start().then(()=>started=true);
  await Promise.resolve();assert.equal(started,false);assert.equal(events[0].phase,'begin');
  review.response({id:'other'});assert.equal(started,false);
  review.response({id:events[0].id});await start;assert.equal(started,true);
  const finish=handlers.agent_end({messages:[{role:'assistant',stopReason:'aborted'}]});
  assert.equal(events[1].loopId,events[0].loopId);assert.equal(events[1].reason,'cancelled');
  review.response({id:events[1].id});await finish;
  await handlers.agent_end({messages:[]});assert.equal(events.length,2);
});
test('loop completion names the checkpoint from the user task',async()=>{
  const handlers={},events=[];
  const review=createLoopReview({emit:event=>events.push(event),timeoutMs:1000});
  review.extension({on:(name,handler)=>handlers[name]=handler});
  const start=handlers.agent_start();review.response({id:events[0].id});await start;
  const finish=handlers.agent_end({messages:[{role:'user',content:[{type:'text',text:'  实现\n时间线  '}]},{role:'assistant',stopReason:'stop'}]});
  assert.equal(events[1].title,'实现 时间线');
  review.response({id:events[1].id});await finish;
});
test('disconnected review hooks have a bounded wait and shutdown releases pending hooks',async()=>{
  const handlers={};const review=createLoopReview({emit:()=>{},timeoutMs:10});
  review.extension({on:(name,handler)=>handlers[name]=handler});
  await handlers.agent_start();const end=handlers.agent_end({messages:[]});review.clear();await end;
});

test('loop finish uses a shorter bounded timeout than begin so slow diffs do not stall completion',async()=>{
  const handlers={},events=[];
  const review=createLoopReview({emit:event=>events.push(event),timeoutMs:5000,finishTimeoutMs:40});
  review.extension({on:(name,handler)=>handlers[name]=handler});
  const start=handlers.agent_start();
  review.response({id:events[0].id});
  await start;
  const t0=Date.now();
  await handlers.agent_end({messages:[{role:'assistant',stopReason:'stop'}]});
  const elapsed=Date.now()-t0;
  assert.equal(events[1].phase,'finish');
  assert.ok(elapsed < 1000, `agent_end waited ${elapsed}ms instead of bounded finishTimeoutMs`);
});

test('ordinary sessions see a named agent bubble without exposing the Widget envelope', () => {
  const data = {requestId:'task-id',source:'agent:a',target:'session:s',status:'queued',task:'Write a poem',sender:'Kimi'};
  const project = (values, widgetId='global-agents') => widgetMessageView({
    customType:'umeko-widget-update', timestamp:8, details:{widgetId,data:{...data,...values}},
    content:'Private metadata\nIncoming message from Legacy. Read data.task.\nStructured data:'
  });
  assert.deepEqual(project({}), {role:'user',text:'Write a poem',origin:{kind:'agent',id:'agent:a',name:'Kimi'},timestamp:8});
  assert.equal(project({sender:undefined}).origin.name, 'Legacy');
  assert.equal(project({source:'session:s',target:'agent:a',status:'completed',result:'Done'}).text,'Done');
  assert.equal(project({sender:undefined,senderName:'Older'}).origin.name, 'Older');
  assert.equal(project({requestId:undefined}),null);
  assert.equal(project({groupChat:true}),null);
  assert.equal(project({},'unrelated'),null);
});

test('in-flight progress joins an active loop without waking an idle session', async () => {
  const sent = [];
  const session = {isStreaming:true, sendCustomMessage: async (_, options) => sent.push(options)};
  const channel = createWidgetMessages({getSession:()=>session, emit:()=>{}});
  await channel.deliver({...update('a'), wake:false, afterTools:true});
  await channel.deliver({...update('b'), wake:false});
  session.isStreaming = false;
  await channel.deliver({...update('c'), wake:false, afterTools:true});
  assert.deepEqual(sent.map(v=>v.triggerTurn), [true, false, false]);
});
