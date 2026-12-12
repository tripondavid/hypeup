"use client";

import { useState } from "react";
import { ArrowRight, BookmarkSimple, CheckCircle, CircleDashed, InstagramLogo, PaperPlaneTilt, TiktokLogo, XCircle } from "@phosphor-icons/react";
import { Dialog } from "@/components/ui";
import { count, eur, percent, PLATFORM } from "@/lib/format";
import { emv } from "@/lib/mock-seed";
import "./discovery.css";

// Illustrative examples only. No campaign, account or social network is queried.
const examples = [
  { handle: "@andrei.vibes", platform: "TIKTOK", avatar: "inf_andrei_tiktok", image: "feature-concert", caption: "Nothing beats the first drop at #Sunwave. Thanks for the energy, VOLT!", views: 184000, likes: 14800, comments: 288 },
  { handle: "@ioana.on.tour", platform: "INSTAGRAM", avatar: "inf_ioana_instagram", image: "feature-creators", caption: "Golden hour by the VOLT stage. One more night of this, please. #Sunwave", views: 96500, likes: 8410, comments: 214 },
  { handle: "@radu.lens", platform: "INSTAGRAM", avatar: "inf_radu_instagram", image: "lasers", caption: "From soundcheck to midnight. The lights at the VOLT stage were unreal. #Sunwave", views: 72400, likes: 4080, comments: 116 },
  { handle: "@elena.laughs", platform: "TIKTOK", avatar: "inf_elena_tiktok", image: "fairground", caption: "We came for the music and ended up on the ferris wheel. #Sunwave", views: 132000, likes: 7590, comments: 278 },
  { handle: "@vlad.moves", platform: "TIKTOK", avatar: "inf_vlad_tiktok", image: "dj", caption: "Best set of the summer. See you next year, VOLT!", views: 48600, likes: 3100, comments: 90 },
  { handle: "@maria.eats", platform: "TIKTOK", avatar: "inf_maria_tiktok", image: "food", caption: "My late-night food guide to #Sunwave. Start at the VOLT bar.", views: 8400, likes: 630, comments: 42 },
] as const;

const posts = examples.map(post => {
  const checks = [
    { label: "VOLT mentioned in caption", pass: /\bVOLT\b/i.test(post.caption) },
    { label: "#Sunwave included", pass: /#Sunwave\b/i.test(post.caption) },
    { label: "At least 10,000 views", pass: post.views >= 10000 },
  ];
  return { ...post, checks, matches: checks.filter(check => check.pass).length,
    engagement: (post.likes + post.comments) / post.views, value: emv(post.platform, post.views, post.likes, post.comments) };
});
type Post = typeof posts[number];
const filters = ["All posts", "TikTok", "Instagram", "Shortlist"] as const;

export default function Discovery() {
  const [filter, setFilter] = useState<typeof filters[number]>("All posts");
  const [sort, setSort] = useState("Best match");
  const [saved, setSaved] = useState<string[]>([]);
  const [selected, setSelected] = useState<{ post: Post; invite: boolean }>();
  const visible = posts.filter(post => filter === "All posts" || PLATFORM[post.platform] === filter ||
    (filter === "Shortlist" && saved.includes(post.handle))).sort((a, b) => {
    if (sort === "Most views") return b.views - a.views;
    if (sort === "Highest engagement") return b.engagement - a.engagement;
    return b.matches - a.matches || b.views - a.views;
  });
  return <div className="organic">
    <header className="page-header">
      <div><div className="row"><h1>Organic discovery</h1><span className="badge discovery-preview">Preview</span></div>
        <p>Find creators already talking about your event. These posts and metrics are examples.</p></div>
    </header>
    <section className="discovery-brief">
      <div><span>Sample campaign</span><h2>VOLT at Sunwave Festival</h2>
        <p>VOLT in caption &nbsp;·&nbsp; #Sunwave &nbsp;·&nbsp; 10,000+ views</p>
      </div>
      <dl>
        <div><dt>Posts found</dt><dd>{posts.length}</dd></div>
        <div><dt>All 3 checks met</dt><dd>{posts.filter(post => post.matches === 3).length}</dd></div>
        <div><dt>Combined views</dt><dd>{count(posts.reduce((n, post) => n + post.views, 0))}</dd></div>
      </dl>
    </section>
    <div className="between discovery-tools">
      <div className="tabs" role="group" aria-label="Filter discoveries">
        {filters.map(label => <button key={label} aria-pressed={filter === label} onClick={() => setFilter(label)}>
          {label}{label === "Shortlist" && " (" + saved.length + ")"}
        </button>)}
      </div>
      <select aria-label="Sort discoveries" value={sort} onChange={event => setSort(event.target.value)}>
        <option>Best match</option><option>Most views</option><option>Highest engagement</option>
      </select>
    </div>
    <div className="lead-grid">{visible.map(post => {
      const Platform = post.platform === "TIKTOK" ? TiktokLogo : InstagramLogo;
      const marked = saved.includes(post.handle);
      return <article key={post.handle} className="panel lead">
        <div className="lead-photo" style={{ backgroundImage: `url(/${post.image}.webp)` }}>
          <div className="between">
            <span><Platform size={17} weight="bold" aria-hidden />{PLATFORM[post.platform]}</span>
            <button aria-pressed={marked} aria-label={"Shortlist " + post.handle}
              onClick={() => setSaved(marked ? saved.filter(id => id !== post.handle) : [...saved, post.handle])}>
              <BookmarkSimple weight={marked ? "fill" : "bold"} size={20} aria-hidden />
            </button>
          </div>
          <h2><img src={`/demo/${post.avatar}.webp`} alt="" />{post.handle}</h2>
        </div>
        <div className="lead-content">
          <p>{post.caption}</p>
          <dl>
            <div><dt>Views</dt><dd>{count(post.views)}</dd></div>
            <div><dt>Engagement</dt><dd>{percent(post.engagement)}</dd></div>
            <div><dt>Est. media value</dt><dd>{eur(post.value)}</dd></div>
          </dl>
          <div className="between">
            <button className="text-button" onClick={() => setSelected({ post, invite: false })}>
              {post.matches === 3 ? <CheckCircle weight="fill" size={18} color="var(--success)" /> : <CircleDashed size={18} />}
              {post.matches}/3 checks <ArrowRight size={14} />
            </button>
            <button className="button primary" onClick={() => setSelected({ post, invite: true })}>
              <PaperPlaneTilt size={17} aria-hidden />Preview invite
            </button>
          </div>
        </div>
      </article>;
    })}</div>
    {!visible.length && <section className="panel empty"><p>Bookmark a creator to add them to your shortlist.</p>
      <button className="text-button" onClick={() => setFilter("All posts")}>Browse all posts</button></section>}
    {selected && <Details post={selected.post} startInvite={selected.invite} close={() => setSelected(undefined)} />}
  </div>;
}

function Details({ post, startInvite, close }: { post: Post; startInvite: boolean; close: () => void }) {
  const [invite, setInvite] = useState(startInvite);
  return <Dialog title={post.handle} onClose={close}>
    <div className="tabs" role="group" aria-label="Creator details">
      <button aria-pressed={!invite} onClick={() => setInvite(false)}>Match details</button>
      <button aria-pressed={invite} onClick={() => setInvite(true)}>Invitation preview</button>
    </div>
    <div className="stack" hidden={invite}>
      <p>{post.caption}</p>
      <p className="muted">{post.views.toLocaleString("en-GB")} views · {count(post.likes)} likes · {count(post.comments)} comments</p>
      {post.checks.map(({ label, pass }) => <div key={label} className="row">
        {pass ? <CheckCircle color="var(--success)" aria-label="Met" size={21} weight="fill" /> :
          <XCircle color="var(--error)" aria-label="Missed" size={21} weight="fill" />}{label}
      </div>)}
      <p className="muted">These checks use the sample caption and view count. Logo visibility and audio would need a separate video review.</p>
    </div>
    <div className="stack" hidden={!invite}>
      <label>Sample message<textarea rows={5} defaultValue={`Hi ${post.handle}, we loved your Sunwave post! Would you like to make a new video for VOLT at the festival? We’d love to share the brief and hear your ideas.`} /></label>
      <p className="muted">Preview only. Edits disappear when you close this window. Nothing is sent and no budget is reserved.</p>
    </div>
    <button className="button" onClick={close}>Close</button>
  </Dialog>;
}
