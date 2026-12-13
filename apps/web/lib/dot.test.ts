import assert from "node:assert/strict";
import test from "node:test";
import type { BlindOffer, Campaign, EventResults, PriceGuide, Submission } from "@contracts/types";
import { activityTopics, draftPriceComparison, draftTopics, reply } from "./dot";
import { queryDot } from "./dot-query";
import { usesKnownNumbers, validatePlan } from "./dot-plan";
import { MockApi } from "./mock";
import type { Api } from "./api";

const mock = (): Api => new MockApi(() => "usr_brand_volt", () => ({
  getItem: () => null, setItem: () => {}, removeItem: () => {},
}));
const guide: PriceGuide = { niche: "tech", events: { lowEur:110, highEur:205, samples:41, brands:11 }, creators:[] };

test("the model can only select approved reads and cannot override account scope", () => {
  const q = {report:"prices", tags:["tech"], followers:20000, days:0, videos:0};
  assert.equal(validatePlan(q,false),"usual prices tech 20000 followers");
  assert.equal(validatePlan(q,true),null);
  for (const change of [{report:"fees"},{report:"creators"},{report:"constructor"},{days:4},
    {user:"another"},{tags:["invalid"]},{followers:-1},{videos:2.5},{sql:"select data"}]) {
    assert.equal(validatePlan({...q,...change},false),null);
  }
});

test("proactive event advice uses per-video prices and calculates an alternative without changing the form", async () => {
  const draft = {price:80,videos:3};
  const topics = draftTopics(guide,draft);
  for (const question of ["Is €500 a fair price?", "really? is it high?",
    "no, i meant my price of 500 per video", "is 500 a high price? And if so, what’s a good price?"]) {
    const comparison = draftPriceComparison(question, guide, draft, 500);
    assert.equal(comparison?.price, 500);
    assert.match(comparison!.text, /€500.*above.*€110–€205/);
  }
  assert.equal(draftPriceComparison("What's a typical budget for 10 tech videos?", guide, draft, 500), undefined);
  assert.match(topics[0].text,/€80.*€110–€205.*tech/);
  assert.equal(topics[0].alert,true);
  assert.match(topics[0].next,/€330.*€240.*2 videos/);
  assert.equal(await queryDot(mock(),"What if I pay €150?",{}),undefined);
  assert.match(reply("What if I pay €150?",topics,topics[0],draft).text,/€450/);
  assert.equal(draft.price,80);
  assert.equal(draftTopics(guide,{price:110,videos:2})[0].alert,false);
  assert.equal(draftTopics(guide,{price:NaN,videos:2}).length,0);
  assert.equal(draftTopics(guide,{price:100,videos:1,followers:5000,free:60})[0].kind,"budget");
});

test("questions run fresh price queries and preserve the niche for follow-up sizing", async () => {
  const client = mock();
  const first = await queryDot(client,"How much should I budget for 10 tech videos?",{});
  assert.match(first!.text,/€1,100–€2,050/);
  const next = await queryDot(client,"For 20k followers",{},first!.query);
  assert.match(next!.text,/€160–€220/);
  assert.ok(usesKnownNumbers("For 20k followers, accepted offers range from €160 to €220.", next!.text));
  assert.equal(usesKnownNumbers("Expect €230 per video.", next!.text), false);
  assert.doesNotMatch(next!.text,/€130–€195/);
  const acceptance = await queryDot(client,"offer acceptance last 30 days",{},next!.query);
  assert.deepEqual(acceptance!.query?.tags,[]);
  const other = await queryDot(client,"What about gaming?",{},next!.query);
  assert.match(other!.text,/Not enough/);
  assert.doesNotMatch(other!.text,/€/);
  assert.match((await queryDot(client,"How fast do creators reply?",{}))!.text,/can’t measure/);
});

test("brand questions cannot pull the team endpoint and narrow cohorts are suppressed", async () => {
  const client = mock();
  let calls = 0;
  client.platformAnalytics = async () => { calls++; throw Error("not allowed"); };
  for (const q of ["Platform fees","Top brands","top creators"]) assert.match((await queryDot(client,q,{}))!.text,/private/);
  assert.equal(calls,0);
  const thin = { ...guide,events:{...guide.events!,brands:4} };
  assert.doesNotMatch((await queryDot({...client, priceGuide:async()=>thin, offers:client.offers, campaigns:client.campaigns,
    platformAnalytics:client.platformAnalytics, brandAnalytics:client.brandAnalytics},"tech prices",{}))!.text,/€/);
});

test("offer answers use distinct decisions, previous time scope and campaign filters", async () => {
  const client = mock();
  const now = Date.now();
  client.offers = async (id?:string) => {
    assert.equal(id,"c");
    return ["ACCEPTED","DECLINED","PENDING","WITHDRAWN"].map((status,i)=>({
      status,createdAt:new Date(now - i*10*86400000).toISOString(),
    })) as BlindOffer[];
  };
  const scope={campaignId:"c"};
  const result = await queryDot(client,"Our acceptance rate",scope);
  assert.match(result!.text,/1 of 2.*50%/);
  assert.match((await queryDot(client,"Last 7 days",scope,result!.query))!.text,/1 of 1.*100%/);
});

test("Dot distinguishes verification, budget, pending offers, repeat payments and checks", () => {
  const campaigns=[{id:"a",title:"Example",status:"OPEN",maxVideos:12,escrowRemainingEur:100,committedEur:20}] as Campaign[];
  const videos=[{campaignId:"a",status:"VERIFIED",payoutStatus:"AWAITING_BUDGET"},
    {campaignId:"a",status:"VERIFIED",payoutStatus:"LIMIT_REACHED"},
    ...Array(2).fill({campaignId:"a",status:"REJECTED"})] as Submission[];
  const offers=Array(2).fill({campaignId:"a",status:"PENDING"});
  const results=[{campaignId:"a",videosRejected:2,topRejectionReasons:[{count:2,label:"Spoken phrase"}]}] as EventResults[];
  const items=activityTopics({campaigns,videos,offers,results,overview:true});
  assert.match(items[0].text,/1 video passed/);
  assert.match(items.find(t=>t.kind==="failures")!.next,/exact line/);
  assert.equal(items.find(t=>t.kind==="offers")!.alert,true);
  assert.match(items.find(t=>t.kind==="repeat")!.text,/no paid creators/);
});
