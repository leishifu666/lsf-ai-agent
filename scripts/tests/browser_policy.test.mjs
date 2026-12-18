import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {browserEntry,geminiModelForTask,taskRoute,critiqueRoute,validateDeepSeekSettings,IMAGE_MODEL,HARK_MODEL,DELEGATE_ROLES,DEFAULT_IMAGE_PROVIDER,OPENAI_IMAGE_MODELS,OPENAI_IMAGE_DEFAULT_MODEL,validateImageSettings,validateFlowImageSettings,validateOpenAIImageSettings,FLOW_IMAGE_RATIOS,BROWSER_PROVIDERS,optionIndex,modelIdFromLabel,freshStudioResult,freshDeepSeekResult} from '../browser_policy.mjs';
import {createAIStudioBrowser} from '../aistudio_browser.mjs';

test('The browser entry defaults to AI Studio and disabled websites cannot be automated',()=>{
  assert.match(browserEntry().url,/aistudio\.google\.com/);
  assert.throws(()=>browserEntry('gemini_web'),/禁用/);
  assert.throws(()=>browserEntry('midjourney'),/人工/);
  assert.throws(()=>browserEntry('unknown'));
  for(const provider of ['kimi','deepseek','zhipu'])assert.equal(browserEntry(provider).enabled,true);
});
test('AI Studio uses its own catalog IDs',()=>{
  for(const task of ['frontend','design'])assert.equal(geminiModelForTask(task),'gemini-3.1-pro-preview');
  for(const task of ['copywriting','copy_review','document','chat'])assert.equal(geminiModelForTask(task),'gemini-4-hydrogen');
  assert.equal(geminiModelForTask('complex'),'gemini-4-neon-xhigh');
  assert.equal(geminiModelForTask('image'),IMAGE_MODEL);
});
test('Image policy rejects other models, 1K and unspecified ratios',()=>{
  const good={model:IMAGE_MODEL,resolution:'2K',aspectRatio:'16:9'};
  assert.deepEqual(validateImageSettings(good),good);
  assert.equal(validateImageSettings({...good,resolution:'4K'}).resolution,'4K');
  assert.equal(validateImageSettings({...good,resolution:'8K'}).resolution,'8K');
  assert.throws(()=>validateImageSettings({...good,model:'gemini-3-pro-image'}),/Nano Banana 3/);
  assert.throws(()=>validateImageSettings({...good,model:'gemini-nano-banana-2.1'}),/Nano Banana 3/);
  assert.throws(()=>validateImageSettings({...good,resolution:'1K'}),/2K/);
  assert.throws(()=>validateImageSettings({...good,aspectRatio:'Auto'}),/比例/);
  assert.equal(taskRoute('image',{model:IMAGE_MODEL}).model,IMAGE_MODEL);
  assert.throws(()=>taskRoute('image',{provider:'aistudio',model:'gemini-4-neon'}),/生图/);
});

test('Flow is an explicit image channel and preserves existing defaults',()=>{
  assert.equal(browserEntry('flow').url,'https://flow.google.com/');
  const route=taskRoute('image',{provider:'flow',model:IMAGE_MODEL});
  assert.equal(route.model,IMAGE_MODEL);
  assert.equal(route.modelLabel,'Nano Banana 3');
  assert.equal(route.count,2);
  assert.deepEqual(route.aspectRatios,['16:9','4:3','1:1','3:4','9:16']);
  assert.equal(Object.hasOwn(route,'thinking'),false);
  assert.equal(taskRoute('image').provider,DEFAULT_IMAGE_PROVIDER);
  assert.equal(taskRoute('image',{provider:'aistudio'}).provider,'aistudio');
  assert.equal(taskRoute('image',{model:IMAGE_MODEL}).provider,'aistudio');
  assert.equal(taskRoute('design').provider,'aistudio');
  assert.throws(()=>taskRoute('code',{provider:'flow'}),/图片任务/);
  assert.throws(()=>taskRoute('image',{provider:'flow',model:'Nano Banana Pro'}),/Nano Banana 3/);
  assert.throws(()=>taskRoute('image',{provider:'flow',model:'Nano Banana 2.1'}),/Nano Banana 3/);
});

test('OpenAI / Codex Image API is the temporary default image channel with 2K fast model',()=>{
  const route=taskRoute('image');
  assert.deepEqual(route,{
    provider:'openai_image',
    channel:'api',
    baseUrl:'https://api.openai.com/v1',
    script:'scripts/openai_image.py',
    model:OPENAI_IMAGE_DEFAULT_MODEL,
    scene:'normal',
    resolution:'2K',
    aspectRatio:'1:1',
    quality:'high',
    complexity:'high',
    outputFormat:'png',
    background:'auto',
  });
  const simpleRoute=taskRoute('image',{scene:'simple'});
  assert.equal(simpleRoute.quality,'medium');
  assert.equal(simpleRoute.complexity,'medium');
  assert.equal(taskRoute('image',{model:OPENAI_IMAGE_MODELS.sunburst}).model,'gpt-image-2.6-sunburst');
  assert.throws(()=>taskRoute('code',{provider:'openai_image'}),/图片任务/);
  assert.throws(()=>taskRoute('image',{provider:'openai_image',model:'gpt-image-2.5-flare'}),/GPT Image 2\.6/);
  assert.throws(()=>taskRoute('image',{provider:'openai_image',model:'dall-e-3'}),/GPT Image 2\.6/);
  assert.deepEqual(validateOpenAIImageSettings({aspectRatio:'16:9'}),{
    model:'gpt-image-2.6-flare',
    scene:'normal',
    resolution:'2K',
    aspectRatio:'16:9',
    quality:'high',
    complexity:'high',
    outputFormat:'png',
    background:'auto',
    n:1,
  });
  assert.deepEqual(validateOpenAIImageSettings({aspectRatio:'1:1',scene:'simple'}),{
    model:'gpt-image-2.6-flare',
    scene:'simple',
    resolution:'2K',
    aspectRatio:'1:1',
    quality:'medium',
    complexity:'medium',
    outputFormat:'png',
    background:'auto',
    n:1,
  });
  assert.equal(validateOpenAIImageSettings({size:'2048x1152'}).size,'2048x1152');
  assert.throws(()=>validateOpenAIImageSettings({size:'2000x1001'}),/16/);
  assert.throws(()=>validateOpenAIImageSettings({size:'4096x4096'}),/边界/);
  assert.throws(()=>validateOpenAIImageSettings({background:'transparent',outputFormat:'jpeg'}),/png 或 webp/);
  assert.throws(()=>validateOpenAIImageSettings({outputFormat:'gif',n:2}),/n=1/);
  assert.throws(()=>validateOpenAIImageSettings({model:'gpt-image-2.5-flare'}),/GPT Image 2\.6/);
  assert.throws(()=>validateOpenAIImageSettings({model:'gpt-image-2.5-sunburst'}),/GPT Image 2\.6/);
});

test('Flow enforces the five observed ratios and user-selected batch limits',()=>{
  for(const aspectRatio of FLOW_IMAGE_RATIOS){
    for(const count of [2,3,4]){
      const settings={model:IMAGE_MODEL,aspectRatio,count};
      assert.deepEqual(validateFlowImageSettings(settings),settings);
    }
  }
  const good={model:IMAGE_MODEL,aspectRatio:'3:4'};
  assert.equal(validateFlowImageSettings(good).count,2);
  for(const count of [0,1,5,2.5,'2',null])assert.throws(()=>validateFlowImageSettings({...good,count}),/每批/);
  for(const aspectRatio of ['Auto','2:3','4:5','21:9',undefined])assert.throws(()=>validateFlowImageSettings({...good,aspectRatio}),/五种比例/);
  for(const model of ['Nano Banana Pro','Nano Banana 2 Lite','Nano Banana 2.1','gemini-nano-banana-2.1',undefined])assert.throws(()=>validateFlowImageSettings({...good,model}),/Nano Banana 3/);
  assert.throws(()=>validateFlowImageSettings({...good,resolution:'2K'}),/高清重塑/);
  assert.throws(()=>validateFlowImageSettings({...good,thinking:'High'}),/控件/);
  // A ratio unavailable in Flow must remain valid in the existing AI Studio channel.
  assert.equal(validateImageSettings({...good,resolution:'4K',aspectRatio:'2:3'}).aspectRatio,'2:3');
});

test('Visible option matching handles observed translation without guessing an unavailable value',()=>{
  assert.equal(optionIndex(['低的','中等的','高的'],'High'),2);
  assert.equal(optionIndex(['1K','2K','4K'],'4K'),2);
  assert.throws(()=>optionIndex(['Minimal','Medium'],'High'),/换值/);
});
test('Canonical image label does not accept similarly named image models',()=>{
  assert.equal(modelIdFromLabel('Nano Banana 3\ngemini-nano-banana-3'),IMAGE_MODEL);
  assert.equal(modelIdFromLabel('Nano Banana 3\n双子座纳米香蕉 3'),IMAGE_MODEL);
  assert.equal(modelIdFromLabel('Nano Banana 2.1\ngemini-nano-banana-2.1'),null);
  assert.equal(modelIdFromLabel('Nano Banana 2.1\n双子座纳米香蕉 2.1'),null);
  assert.equal(modelIdFromLabel('Nano Banana 2 Lite'),null);
  assert.equal(modelIdFromLabel('Nano Banana Pro'),null);
  assert.equal(modelIdFromLabel('Gemini 3.1 Pro 预览'),'gemini-3.1-pro-preview');
  assert.equal(modelIdFromLabel('双子座4号氢\n双子-4-氢'),'gemini-4-hydrogen');
  assert.equal(modelIdFromLabel('Gemini 4 Neon\ngemini-4-neon-xhigh'),'gemini-4-neon-xhigh');
  assert.equal(modelIdFromLabel('Gemini 4 Neon Extra High'),'gemini-4-neon-xhigh');
  assert.equal(modelIdFromLabel('Gemini 4 Neon\ngemini-4-neon'),null);
  assert.equal(modelIdFromLabel('Gemini 4 Argon\ngemini-4-argon'),null);
  assert.equal(modelIdFromLabel('Gemini 4 Argon\ngemini-4-carbon'),null);
});
test('A streaming preview, stale body, or completed error cannot be delivered',()=>{
  const done={responseCount:2,complete:true,error:false,answer:'answer',images:[]};
  assert.equal(freshStudioResult(done,1),true);
  assert.equal(freshStudioResult(done,2),false);
  assert.equal(freshStudioResult({...done,complete:false},1),false);
  assert.equal(freshStudioResult({...done,error:true},1),false);
  assert.equal(freshStudioResult({...done,answer:'',images:[{width:2752,loaded:true}]},1),true);
});
test('Image helper refuses another model before browser interaction',async()=>{
  const studio=createAIStudioBrowser({}, {task:'image'});
  await assert.rejects(studio.selectModel('gemini-3-pro-image'),/不允许/);
  await assert.rejects(studio.configureImage({resolution:'1K'}),/2K/);
});

test('Virtualized conversation counts do not hide a new answer or accept an old one',()=>{
  const done={responseCount:2,responseId:'8',complete:true,error:false,answer:'new',images:[]};
  for(const check of [freshStudioResult,freshDeepSeekResult]){
    assert.equal(check(done,3,'6'),true);
    assert.equal(check(done,1,'8'),false);
    assert.equal(check({...done,complete:false},3,'6'),false);
  }
});

test('User task routing separates visual design, implementation and copywriting',()=>{
  assert.equal(taskRoute('design').model,'gemini-3.1-pro-preview');
  assert.equal(taskRoute('frontend').provider,'deepseek');
  assert.equal(taskRoute('code').provider,'codex');
  assert.equal(taskRoute('code').model,'gpt-6.3-astra');
  assert.equal(taskRoute('code').thinking,'max');
  assert.equal(taskRoute('review').provider,'codex');
  assert.equal(taskRoute('review').model,'gpt-6.3-astra');
  assert.equal(taskRoute('review').thinking,'max');
  for (const task of ['copywriting','copy_review','document']) {
    assert.deepEqual(taskRoute(task), {
      provider: 'antigravity', model: 'gemini-4-hydrogen-high', thinking: 'High',
      fallbacks: [{provider: 'aistudio', model: 'gemini-4-hydrogen', thinking: 'High'}],
    });
  }
  assert.equal(taskRoute('copywriting',{provider:'aistudio'}).model,'gemini-4-hydrogen');
  assert.equal(taskRoute('copywriting',{model:'gemini-3.1-pro-preview'}).provider,'aistudio');
  assert.throws(()=>taskRoute('copywriting',{provider:'aistudio',model:'gemini-4-hydrogen-high'}),/型号/);
  assert.throws(()=>taskRoute('image',{provider:'kimi'}),/生图/);
  assert.throws(()=>taskRoute('unknown'),/未知任务/);
  assert.equal(taskRoute('design',{provider:'kimi'}).model,'K3');
  const zhipu = taskRoute('chat',{provider:'zhipu'});
  assert.equal(zhipu.model,'GLM-5.3');
  assert.equal(zhipu.thinking,'极致');
  assert.equal(zhipu.search,'verify_switch_when_needed');
});

test('Codex uses Astra max for implementation/review, Astra ultra for architecture/3D, and Luna low for extraction',()=>{
  for (const task of ['chat','code','frontend','complex','review']) {
    assert.deepEqual(taskRoute(task,{provider:'codex'}),{
      provider:'codex', model:'gpt-6.3-astra', thinking:'max',
    });
  }
  for (const task of ['design','architecture']) {
    assert.deepEqual(taskRoute(task,{provider:'codex'}),{
      provider:'codex', model:'gpt-6.3-astra', thinking:'ultra',
    });
  }
  assert.deepEqual(taskRoute('extraction'),{
    provider:'codex', model:'gpt-6-luna', thinking:'low',
  });
  assert.deepEqual(taskRoute('code',{model:'gpt-6-luna'}),{
    provider:'codex', model:'gpt-6-luna', thinking:'low',
  });
  assert.throws(()=>taskRoute('code',{model:'gpt-6.2-sol'}),/型号/);
  assert.throws(()=>taskRoute('code',{model:'gpt-6.1-sol'}),/型号/);
  assert.throws(()=>taskRoute('image',{model:'gpt-6.3-astra'}),/生图/);
  assert.throws(()=>taskRoute('motion',{provider:'codex'}),/Hark/);
  assert.throws(()=>taskRoute('code',{provider:'codex',model:'unknown'}),/型号/);
  assert.throws(()=>taskRoute('code',{provider:'hark',model:'gpt-6.3-astra'}),/型号/);
});

test('Copywriting, copy review, and document routes accept Gemini or Claude',()=>{
  for (const task of ['copywriting','copy_review','document']) {
    assert.equal(taskRoute(task,{provider:'aistudio'}).provider,'aistudio');
    assert.equal(taskRoute(task,{model:HARK_MODEL}).provider,'hark');
    assert.throws(()=>taskRoute(task,{model:'gpt-6.3-astra'}),/Gemini 或 Claude/);
    assert.throws(()=>taskRoute(task,{provider:'codex'}),/Gemini 或 Claude/);
    assert.throws(()=>taskRoute(task,{provider:'zhipu'}),/Gemini 或 Claude/);
  }
});

test('Complex architecture and programming use Gemini 4 Neon Extra High with AI Studio/Hark fallback and no Argon',()=>{
  const route = taskRoute('complex');
  assert.equal(route.model, 'gemini-4-neon-xhigh');
  assert.equal(route.thinking, 'Extra High');
  assert.deepEqual(route.fallbacks, [
    {provider:'aistudio', model:'gemini-4-neon-xhigh', thinking:'Extra High'},
    {provider:'hark', model:HARK_MODEL, thinking:'site_default'},
  ]);
  assert.deepEqual(taskRoute('complex',{provider:'aistudio'}),{
    provider:'aistudio', model:'gemini-4-neon-xhigh', thinking:'Extra High',
  });
  assert.deepEqual(taskRoute('code',{provider:'antigravity'}), route);
  assert.deepEqual(taskRoute('architecture'), route);
  assert.deepEqual(taskRoute('review',{provider:'antigravity'}), route);
  assert.throws(()=>taskRoute('complex',{provider:'antigravity',model:'gemini-4-argon-high'}),/Argon/);
  assert.throws(()=>taskRoute('complex',{provider:'antigravity',model:'gemini-4-neon-high'}),/Extra High/);
});

test('Public browser routes expose only the supported provider set',()=>{
  assert.deepEqual(Object.keys(BROWSER_PROVIDERS).filter(key=>BROWSER_PROVIDERS[key].enabled).sort(),
    ['aistudio','deepseek','flow','hark','kimi','zhipu']);
  assert.deepEqual(Object.keys(BROWSER_PROVIDERS).filter(key=>!BROWSER_PROVIDERS[key].enabled).sort(),
    ['gemini_web','midjourney']);
  assert.throws(()=>taskRoute('code',{provider:'unsupported-provider'}),/未知外部模型入口/);
  assert.throws(()=>taskRoute('copywriting',{model:'unsupported-model'}),/型号/);
});

test('Code-driven video and motion use Hark projects with the chat fallback',()=>{
  assert.equal(browserEntry('hark').url,'https://hark.com/projects/new');
  for(const task of ['video','motion']){
    const route = taskRoute(task);
    assert.equal(route.provider,'hark');
    assert.equal(route.model,HARK_MODEL);
    assert.equal(route.modelSelection,'site_default');
    assert.equal(route.thinking,'site_default');
    assert.equal(route.newProjectPerConversation,true);
    assert.equal(route.fallbackUrl,'https://hark.com/chat');
    assert.throws(()=>taskRoute(task,{provider:'deepseek'}),/Hark/);
  }
});

test('Explicit Claude tasks use Hark without overriding existing task defaults',()=>{
  for(const task of ['copywriting','copy_review','design','frontend','code','complex','chat']){
    assert.equal(taskRoute(task,{provider:'hark'}).model,HARK_MODEL);
    assert.equal(taskRoute(task,{model:HARK_MODEL}).provider,'hark');
    assert.equal(taskRoute(task,{provider:'hark',model:HARK_MODEL}).model,HARK_MODEL);
  }
  assert.equal(taskRoute('design').provider,'aistudio');
  assert.equal(taskRoute('copywriting').provider,'antigravity');
  assert.equal(taskRoute('frontend').provider,'deepseek');
  assert.equal(taskRoute('code').provider,'codex');
  assert.throws(()=>taskRoute('copywriting',{provider:'deepseek',model:HARK_MODEL}),/型号/);
  assert.throws(()=>taskRoute('code',{provider:'hark',model:'Claude Opus 4.6'}),/型号/);
  assert.throws(()=>taskRoute('image',{provider:'hark'}),/生图/);
  assert.throws(()=>taskRoute('image',{model:HARK_MODEL}),/生图/);
  assert.throws(()=>taskRoute('unknown',{provider:'hark'}),/未知任务/);
  // Claude / Opus / CC aliases always normalize to Hark web, never local Claude Code CLI.
  for(const alias of ['claude','cc','claude-code','opus','克劳德']){
    const byProvider=taskRoute('code',{provider:alias});
    assert.equal(byProvider.provider,'hark');
    assert.equal(byProvider.model,HARK_MODEL);
    assert.equal(byProvider.fallbackUrl,'https://hark.com/chat');
  }
  for(const modelAlias of ['claude','opus','Claude Opus 5.5','claude-opus-5.5']){
    assert.equal(taskRoute('frontend',{model:modelAlias}).provider,'hark');
    assert.equal(taskRoute('copywriting',{model:modelAlias}).provider,'hark');
  }
});

test('OpenCode CLI is supported explicitly and delegate roles keep expected modes',()=>{
  const oc=taskRoute('code',{provider:'opencode'});
  assert.deepEqual(oc,{
    provider:'opencode',
    channel:'cli',
    script:'scripts/cli_delegate.py',
    model:'cli_default',
    thinking:'cli_default',
  });
  assert.equal(taskRoute('complex',{provider:'oc',model:'openai/gpt-5'}).model,'openai/gpt-5');
  assert.throws(()=>taskRoute('copywriting',{provider:'opencode'}),/Gemini 或 Claude/);
  assert.throws(()=>taskRoute('image',{provider:'opencode'}),/生图/);
  assert.throws(()=>taskRoute('motion',{provider:'opencode'}),/Hark/);
  assert.deepEqual(critiqueRoute('codex'),{
    provider:'antigravity',
    model:'gemini-4-neon-xhigh',
    thinking:'Extra High',
  });
  assert.deepEqual(critiqueRoute('antigravity'),{
    provider:'codex',
    model:'gpt-6.3-astra',
    thinking:'ultra',
  });
  assert.throws(()=>critiqueRoute('unknown'),/交叉路由/);
  assert.equal(DELEGATE_ROLES.implement.mode,'write');
  assert.equal(DELEGATE_ROLES.implement.model,'gpt-6.3-astra');
  assert.equal(DELEGATE_ROLES.implement.effort,'max');
  assert.equal(DELEGATE_ROLES.review.mode,'read');
  assert.equal(DELEGATE_ROLES.review.model,'gpt-6.3-astra');
  assert.equal(DELEGATE_ROLES.review.effort,'max');
  assert.equal(DELEGATE_ROLES.critique.byHost.codex.model,'gemini-4-neon-xhigh');
  assert.equal(DELEGATE_ROLES.critique.byHost.antigravity.model,'gpt-6.3-astra');
  assert.equal(DELEGATE_ROLES.critique.byHost.antigravity.effort,'ultra');
  assert.equal(DELEGATE_ROLES.diagnose.slots,2);
  assert.equal(DELEGATE_ROLES.diagnose.targets[0].model,'gpt-6.3-astra');
  assert.equal(DELEGATE_ROLES.diagnose.targets[0].effort,'ultra');
  assert.equal(DELEGATE_ROLES.diagnose.targets[1].model,'gemini-4-neon-xhigh');
});

test('AI Studio waits for setting and switch readback instead of rejecting a transient label',async()=>{
  let settled=false;
  const calls=[];
  const page={
    async click(selector){calls.push(selector);settled=false;},
    async waitForFunction(fn,args){
      calls.push('wait');
      if(args.accepted)assert.ok(args.accepted.includes('高的'));
      settled=true;
    },
    async evaluate(fn){
      if(String(fn).includes("querySelectorAll('mat-option')"))return ['Low','Medium','High'];
      return {settings:{'Thinking Level':settled?'高的':''},switches:{'Grounding with Google Search':settled}};
    },
  };
  const studio=createAIStudioBrowser(page);
  assert.equal((await studio.selectSetting('Thinking Level','High')).settings['Thinking Level'],'高的');
  settled=false;
  assert.equal((await studio.setSwitch('Grounding with Google Search',true)).switches['Grounding with Google Search'],true);
  assert.equal(calls.filter(c=>c==='wait').length,2);
});

test('DeepSeek routes require both switches before submission',()=>{
  assert.deepEqual(validateDeepSeekSettings(taskRoute('frontend')),{thinking:true,search:true});
  assert.deepEqual(validateDeepSeekSettings(taskRoute('code',{provider:'deepseek'})),{thinking:true,search:true});
  assert.throws(()=>validateDeepSeekSettings({thinking:true,search:false}),/同时/);
  assert.throws(()=>validateDeepSeekSettings({thinking:false,search:true}),/同时/);
});

test('AI Studio does not call a returning Run button with an unfinished body complete',async()=>{
  let footer=false;
  let answer='';
  let notice='';
  const last={
    get innerText(){ return notice || answer; },
    querySelector(selector){return selector==='.turn-footer'?(footer?{}:null):{innerText:answer};},
    querySelectorAll(){return [];},
    closest(){return {id:'turn-new'};},
  };
  const run={innerText:'Run\nkeyboard_return',disabled:false,getAttribute(){return null;},getClientRects(){return [{}];}};
  const document={
    querySelector(){return null;},
    querySelectorAll(selector){
      if(selector==='button')return [run];
      if(selector.includes('ms-chat-turn'))return [last];
      return [];
    },
  };
  const page={
    async evaluate(fn,args){return vm.runInNewContext(`(${fn.toString()})(args)`,{document,args,getComputedStyle(){return {visibility:'visible'};}});},
    async waitForFunction(fn,args){assert.equal(await this.evaluate(fn,args),true);},
  };
  const studio=createAIStudioBrowser(page);
  assert.equal((await studio.inspect()).complete,false);
  answer='ready';
  assert.equal((await studio.inspect()).complete,false);
  footer=true;
  assert.equal((await studio.inspect()).complete,true);
  answer='The API may return RESOURCE_EXHAUSTED.';
  assert.equal((await studio.inspect()).complete,true);
  answer='';
  notice='Rate limit exceeded for this model';
  await assert.rejects(studio.waitForResult({previousCount:0}), {code:'AISTUDIO_QUOTA'});
  notice='An internal error occurred';
  await assert.rejects(studio.waitForResult({previousCount:0}), {code:'AISTUDIO_GENERATION'});
});
