"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ArrowRight, ArrowUp, CaretDown, X } from "@phosphor-icons/react";
import type { Campaign, PriceGuide, Submission } from "@contracts/types";
import { api, isMock, readSession } from "@/lib/api";
import { dotAI } from "@/lib/dot-ai";
import { activityTopics, draftPriceComparison, reply, type Draft, type Topic } from "@/lib/dot";
import { queryDot, type Query, type Scope } from "@/lib/dot-query";
import { useLoad } from "@/lib/hooks";
import styles from "./dot.module.css";

type Line = { text: string; user?: boolean; link?: Topic["link"] };
const token = () => readSession()?.token ?? "";
const anonymize = (text: string) => text.replace(/^[^\n]+? · (?=\d)/, "");
const notices = new Map<string,Promise<string>>();
const shownNotices = new Map<string,string>();

function wasShown(key: string, facts: string) {
  try {
    return sessionStorage.getItem(key) === facts;
  } catch {
    return shownNotices.get(key) === facts;
  }
}

function rememberNotice(key: string, facts: string) {
  try {
    sessionStorage.setItem(key, facts);
  } catch {
    shownNotices.set(key, facts);
  }
}

function getNotice(signal:string, text:string) {
  const cached = notices.get(signal);
  if (cached) return cached;
  const job = dotAI(token(),"alert","",anonymize(text)).then(result=>result.value ?? "").catch(()=>"");
  notices.set(signal,job);
  if (notices.size>32) notices.delete(notices.keys().next().value!);
  void job.then(result=>{if(!result) notices.delete(signal);});
  return job;
}
const intro = "Ask me about marketplace prices or your own event results.";
const brandQuestions = [
  "What do brands usually budget for 10 tech videos?",
  "What was our offer acceptance rate in the last 30 days?",
  "What were the most common reasons our videos got rejected?",
  "How many creators accepted offers for more than one of our events?",
];
const teamQuestions = [
  "How much did HypeUp collect in platform fees?",
  "Why were videos rejected in the last 30 days?",
  "Which brands spent the most?",
];
const DotFace = () => <span className={styles.face} aria-hidden="true"><i /><i /></span>;

export function EventDot({ campaigns, videos, overview = false }: {
  campaigns: Campaign[]; videos: Submission[]; overview?: boolean;
}) {
  const event = overview ? undefined : campaigns[0];
  const key = event?.id ?? "overview";
  const {data: offers, error: offersError} = useLoad(() => api.offers(event?.id), "dot-offers:" + key, 20000);
  const {data: results, error: resultsError} = useLoad(
    () => api.brandAnalytics({ campaignId: event?.id }), "dot-reasons:" + key, 20000);
  const topics = activityTopics({ campaigns, videos, overview, offers: offersError ? undefined : offers,
    results: resultsError ? undefined : results?.events });
  return <Dot key={key} topics={topics} scope={{ campaignId: event?.id, tags: event?.tags }} />;
}

export function Dot({ topics = [], scope = {}, draft, guide, inline = false }: {
  topics?: Topic[]; scope?: Scope; draft?: Draft; guide?: PriceGuide; inline?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<Line[]>([]);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [hidden, setHidden] = useState("");
  const [ready, setReady] = useState({signal:"", text:""});
  const [active, setActive] = useState<Topic["kind"]>();
  const conversation = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const previous = useRef<{query: Query; basis?: string} | undefined>(undefined);
  const discussedPrice = useRef<{price: number; draftPrice: number} | undefined>(undefined);
  const run = useRef(0);
  const current = topics.find(t => t.kind === active) ?? topics[0];
  const alert = topics.find(t => t.alert);
  const alertScope = alert?.eventId ?? (draft ? inline ? "offer:" + scope.campaignId : "event-draft" : scope.campaignId);
  const alertKey = alert ? JSON.stringify(["hypeup.dot.shown", alertScope, alert.kind]) : "";
  const signal = alert ? JSON.stringify([alertKey, alert.text]) : "";
  const alertText = alert?.text;
  const alertFacts = alert?.facts ?? alertText;
  const alertHref = alert?.link?.href;
  const alertLabel = alert?.link?.label;
  const sample = isMock ? "Demo data" : process.env.NEXT_PUBLIC_DATA_LABEL;

  useEffect(() => {
    if (!signal || !alertText || !alertFacts || hidden === signal || open || isMock) return;
    const user = readSession()?.user;
    if (!user) return;
    const key = JSON.stringify([user.id, alertKey]);
    const facts = anonymize(alertText);
    if (wasShown(key, facts)) return;
    let active = true;
    let hide: ReturnType<typeof setTimeout>;
    const timer = setTimeout(async () => {
      const text = await getNotice(signal,alertFacts);
      if (!active || !text || wasShown(key, facts)) return;
      rememberNotice(key, facts);
      const prefix = alertText.slice(0,alertText.length-anonymize(alertText).length);
      const notice = prefix + text;
      const link = alertHref && alertLabel ? { href: alertHref, label: alertLabel } : undefined;
      setReady({signal,text:notice});
      setMessages(old => [...old.slice(-19), {
        text: !old.length && sample ? `${notice} This preview uses simulated data.` : notice,
        link,
      }]);
      hide = setTimeout(() => setHidden(signal), 18000);
    }, 850);
    return () => { active=false; clearTimeout(timer); clearTimeout(hide); };
  }, [alertKey, signal, alertText, alertFacts, alertHref, alertLabel, hidden, open, sample]);
  useEffect(() => {
    if (open) input.current?.focus({preventScroll:true});
  }, [open]);
  useEffect(() => {
    const log = conversation.current;
    if (log) log.scrollTop = log.scrollHeight;
  }, [messages, open, busy]);
  useEffect(() => () => { run.current++; }, []);

  function toggle() {
    if (!open) {
      const greeting = scope.team ? "Ask about HypeUp’s fees, top creators or verification results." : intro;
      setMessages(old => old.length ? old : [{
        text: sample ? `${greeting} This preview uses simulated data.` : greeting,
        link: topics[0]?.link,
      }]);
    }
    setOpen(!open);
    setHidden(signal);
    if (open) requestAnimationFrame(() => trigger.current?.focus({preventScroll:true}));
  }
  async function ask(raw: string) {
    const text = raw.trim();
    if (!text || busy) return;
    const id = ++run.current;
    setBusy(true);
    setTyped("");
    setMessages(old => [...old.slice(-18), {user:true, text}]);
    try {
      const prior = previous.current;
      const earlierQuestions = messages.filter(line => line.user).slice(-3).map(line => line.text).join("\n");
      const why = /^(why|source|how do you know)\??$/i.test(text);
      const recentPrice = discussedPrice.current;
      const priceInContext = recentPrice && recentPrice.draftPrice === draft?.price
        ? recentPrice.price
        : draft && !(why && prior) && topics.some(topic => topic.kind === "price") ? draft.price : undefined;
      const comparison = draft && draftPriceComparison(text, guide, draft, priceInContext);
      const plan = why || comparison ? {value:text} : await dotAI(token(),"plan",text,JSON.stringify(prior?.query ?? {}),earlierQuestions);
      if (run.current !== id) return;
      if (!plan.value) { setMessages(old=>[...old,{text:plan.error!}]); return; }
      const command = plan.value==="local" ? text : plan.value;
      const report = comparison ? {text: comparison.text} : why && prior?.basis ?
        {text:prior.basis,query:prior.query,basis:prior.basis} : await queryDot(api, command, scope, prior?.query);
      const local = reply(text,topics,current,draft);
      const topic = report ? undefined : local.topic;
      const facts = report?.text ?? local.text;
      const basis = report?.basis;
      const privateList = report?.query?.metric==="creators" || report?.query?.metric==="brands";
      const context = comparison ? [
        "The draft price is the price under discussion. For a recommendation, use the comparable range as a starting point. The data does not establish a single best price.",
        comparison.facts,
      ].join("\n") : privateList ? "The ranking will appear below your reply. Introduce the report in one sentence without naming anyone or giving numbers." :
        [anonymize(facts),basis,topic?.why,topic?.next].filter(Boolean).join("\n").slice(0,2500);
      const response = await dotAI(token(),"answer",text,context,earlierQuestions);
      if (run.current !== id) return;
      if (report?.query) {
        previous.current = {query:report.query,basis};
        discussedPrice.current = undefined;
      }
      if (comparison && draft) discussedPrice.current = {price: comparison.price, draftPrice: draft.price};
      setActive(topic?.kind);
      const answer = response.value && privateList ? `${response.value}\n\n${facts}` : response.value ?? response.error!;
      setMessages(old=>[...old,{text:answer,link:topic?.link}]);
    } catch {
      if (run.current === id) setMessages(old => [...old, {text:"I couldn’t load that report. Check the connection and try again."}]);
    } finally {
      if (run.current === id) setBusy(false);
    }
  }

  const announce = !!signal && ready.signal === signal && hidden !== signal;
  return <aside aria-label="Dot assistant" className={inline ? styles.inline : styles.dock}
    onKeyDown={e=>{ if (open && e.key === "Escape") { e.preventDefault(); e.stopPropagation(); toggle(); } }}>
    {!open && <div className={styles.launch}>
      {announce && alert ? <div className={styles.nudge} role="status">
        <button type="button" className={styles.dismiss} onClick={()=>setHidden(signal)} aria-label="Dismiss Dot tip"><X size={16}/></button>
        <button ref={trigger} type="button" className={styles.read} onClick={toggle}>
          <span className={styles.name}><DotFace/>Dot {sample && <small>{sample}</small>}</span>
          <span>{ready.text}</span>
          <strong>Ask Dot <ArrowRight size={15}/></strong>
        </button>
      </div> : <button type="button" ref={trigger} className={styles.start} onClick={toggle} aria-label="Ask Dot" aria-expanded={false}>
        <DotFace/>Ask Dot
      </button>}
    </div>}
    {open && <section className={styles.chat} aria-label="Ask Dot">
      <div className={styles.head}><span className={styles.name}><DotFace/>Dot</span>
        <button type="button" onClick={toggle} aria-label="Minimize Dot"><CaretDown size={20}/></button></div>
      <div className={styles.log} ref={conversation} role="log" aria-live="polite">
        {messages.map((line,i)=><div key={i} className={line.user?styles.mine:styles.theirs}>
          {line.text}
          {line.link && <Link href={line.link.href} onClick={toggle}>{line.link.label} <ArrowRight size={14}/></Link>}
        </div>)}
        {!messages.some(line => line.user) && <ul className={styles.examples} aria-label="Example questions">
          {(scope.team ? teamQuestions : brandQuestions).map(question => <li key={question}>
            <button type="button" onClick={() => {
              input.current?.focus({ preventScroll: true });
              void ask(question);
            }}>{question}</button>
          </li>)}
        </ul>}
        {busy && <span className="muted">Checking the data…</span>}
      </div>
      <div className={styles.compose}>
        <input ref={input} value={typed} onChange={e=>setTyped(e.target.value)} maxLength={240} autoComplete="off"
          aria-label="Question for Dot"
          onKeyDown={e=>{ if(e.key==="Enter"&&!e.nativeEvent.isComposing){e.preventDefault();void ask(typed);} }}/>
        <button type="button" disabled={busy||!typed.trim()} aria-label="Send question" onClick={()=>ask(typed)}><ArrowUp weight="bold" size={18}/></button>
      </div>
    </section>}
  </aside>;
}
