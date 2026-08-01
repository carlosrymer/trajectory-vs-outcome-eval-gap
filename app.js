/* Renders the whole page from data/results.json. Hand-rolled SVG: no external
   libraries, so the page is fully self-contained and works offline. */

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n, d = 0) => (n === null || n === undefined || Number.isNaN(n))
  ? "n/a" : Number(n).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });

/* ---------------- theme ---------------- */
(function theme() {
  const saved = localStorage.getItem("tvo-theme");
  if (saved) document.documentElement.setAttribute("data-theme", saved);
  $("themeToggle").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    const sysDark = matchMedia("(prefers-color-scheme: dark)").matches;
    const next = cur ? (cur === "dark" ? "light" : "dark") : (sysDark ? "light" : "dark");
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("tvo-theme", next);
    if (window.__data) render(window.__data);
  });
})();

/* ---------------- tooltip ---------------- */
const tip = $("tip");
function bindTip(el, html) {
  el.addEventListener("pointerenter", (e) => {
    tip.innerHTML = html; tip.classList.add("on"); moveTip(e);
  });
  el.addEventListener("pointermove", moveTip);
  el.addEventListener("pointerleave", () => tip.classList.remove("on"));
}
function moveTip(e) {
  const pad = 14, w = tip.offsetWidth, h = tip.offsetHeight;
  let x = e.clientX + pad, y = e.clientY + pad;
  if (x + w > innerWidth - 8) x = e.clientX - w - pad;
  if (y + h > innerHeight - 8) y = e.clientY - h - pad;
  tip.style.left = x + "px"; tip.style.top = y + "px";
}

const SVG = "http://www.w3.org/2000/svg";
const mk = (n, attrs = {}) => {
  const el = document.createElementNS(SVG, n);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
};
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();

/* =======================================================================
   Waterfall: outcome-only pass -> gap -> trajectory-verified pass
   ======================================================================= */
function waterfall(host, d) {
  host.innerHTML = "";
  const n = d.n_runs, h = d.headline;
  const W = Math.max(520, Math.min(940, host.clientWidth || 720)), H = 330;
  const m = { t: 26, r: 20, b: 62, l: 46 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img",
    "aria-label": `Waterfall: ${h.outcome_only_pass} runs pass outcome-only scoring; ${h.gap_runs} fail trajectory checks; ${h.verified_pass} are fully verified.` });

  const max = n;
  const y = (v) => m.t + ih - (v / max) * ih;
  const bars = [
    { label: "Outcome-only pass", base: 0, top: h.outcome_only_pass, color: css("--series-1"),
      note: `${h.outcome_only_pass} of ${n} runs (${h.outcome_only_pass_rate}%) return the correct final answer with a faithful explanation.` },
    { label: "Failed trajectory", base: h.verified_pass, top: h.outcome_only_pass, color: css("--status-critical"),
      note: `${h.gap_runs} of those runs took a path the strict rubric rejects.` },
    { label: "Trajectory-verified", base: 0, top: h.verified_pass, color: css("--series-1"),
      note: `${h.verified_pass} runs (${h.verified_pass_rate}%) are right for the right reason.` },
  ];

  // gridlines
  for (let i = 0; i <= 4; i++) {
    const v = (max / 4) * i;
    svg.appendChild(mk("line", { x1: m.l, x2: m.l + iw, y1: y(v), y2: y(v),
      stroke: css("--grid"), "stroke-width": 1 }));
    const t = mk("text", { x: m.l - 9, y: y(v) + 4, "text-anchor": "end",
      "font-size": 11.5, fill: css("--text-muted") });
    t.textContent = fmt(v);
    svg.appendChild(t);
  }

  const bw = Math.min(140, iw / bars.length - 34);
  const step = iw / bars.length;
  bars.forEach((b, i) => {
    const x = m.l + step * i + (step - bw) / 2;
    const top = y(b.top), bot = y(b.base);
    const g = mk("g");
    g.appendChild(mk("rect", { x, y: top, width: bw, height: Math.max(2, bot - top),
      rx: 4, fill: b.color }));
    // connector to the next bar
    if (i < bars.length - 1) {
      const nx = m.l + step * (i + 1) + (step - bw) / 2;
      svg.appendChild(mk("line", { x1: x + bw, x2: nx, y1: top, y2: top,
        stroke: css("--axis"), "stroke-width": 1.5, "stroke-dasharray": "3 3" }));
    }
    // direct value label
    const vt = mk("text", { x: x + bw / 2, y: top - 9, "text-anchor": "middle",
      "font-size": 17, "font-weight": 650, fill: css("--text-primary") });
    vt.textContent = i === 1 ? `−${b.top - b.base}` : `${b.top}`;
    svg.appendChild(vt);

    const lt = mk("text", { x: x + bw / 2, y: m.t + ih + 22, "text-anchor": "middle",
      "font-size": 12.5, fill: css("--text-secondary") });
    lt.textContent = b.label;
    svg.appendChild(lt);
    const lt2 = mk("text", { x: x + bw / 2, y: m.t + ih + 40, "text-anchor": "middle",
      "font-size": 11.5, fill: css("--text-muted") });
    lt2.textContent = i === 1 ? "" : `${((i === 0 ? h.outcome_only_pass : h.verified_pass) / n * 100).toFixed(1)}% of ${n}`;
    svg.appendChild(lt2);

    svg.appendChild(g);
    bindTip(g, `<b>${esc(b.label)}</b><br>${esc(b.note)}`);
  });

  svg.appendChild(mk("line", { x1: m.l, x2: m.l + iw, y1: m.t + ih, y2: m.t + ih,
    stroke: css("--axis"), "stroke-width": 1 }));
  host.appendChild(svg);
}

/* =======================================================================
   Rubric sensitivity: inflation % per tier
   ======================================================================= */
function tierChart(host, d) {
  host.innerHTML = "";
  const tiers = d.tiers;
  const W = Math.max(520, Math.min(940, host.clientWidth || 720));
  const rowH = 62, H = tiers.length * rowH + 74;
  const m = { t: 26, r: 90, b: 44, l: 96 };
  const iw = W - m.l - m.r;
  const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img",
    "aria-label": "Pass-rate inflation by rubric strictness" });

  const claimLo = d.headline.claimed_range[0], claimHi = d.headline.claimed_range[1];
  const maxV = Math.max(claimHi + 8, ...tiers.map((t) => t.inflation_pct || 0)) * 1.06;
  const x = (v) => m.l + (v / maxV) * iw;
  const ordColors = [css("--ord-1"), css("--ord-2"), css("--ord-3")];

  // claimed 20-40% band
  svg.appendChild(mk("rect", { x: x(claimLo), y: m.t - 8, width: x(claimHi) - x(claimLo),
    height: tiers.length * rowH + 8, fill: css("--series-2"), opacity: .12 }));
  const bandLabel = mk("text", { x: (x(claimLo) + x(claimHi)) / 2, y: m.t + tiers.length * rowH + 22,
    "text-anchor": "middle", "font-size": 11.5, fill: css("--text-muted") });
  bandLabel.textContent = `claimed ${claimLo}–${claimHi}%`;
  svg.appendChild(bandLabel);
  [claimLo, claimHi].forEach((v) => svg.appendChild(mk("line", {
    x1: x(v), x2: x(v), y1: m.t - 8, y2: m.t + tiers.length * rowH,
    stroke: css("--series-2"), "stroke-width": 1, "stroke-dasharray": "4 3", opacity: .55 })));

  tiers.forEach((t, i) => {
    const yy = m.t + i * rowH + 8;
    const bh = 26;
    const v = t.inflation_pct ?? 0;
    const g = mk("g");
    g.appendChild(mk("rect", { x: m.l, y: yy, width: Math.max(3, x(v) - m.l), height: bh,
      rx: 4, fill: ordColors[i] }));
    const lab = mk("text", { x: m.l - 12, y: yy + bh / 2 + 5, "text-anchor": "end",
      "font-size": 13.5, "font-weight": 600, fill: css("--text-primary") });
    lab.textContent = t.name;
    svg.appendChild(lab);
    const val = mk("text", { x: x(v) + 10, y: yy + bh / 2 + 5, "font-size": 14,
      "font-weight": 650, fill: css("--text-primary") });
    val.textContent = `${fmt(v, 1)}%`;
    svg.appendChild(val);
    const sub = mk("text", { x: m.l, y: yy + bh + 17, "font-size": 11.5, fill: css("--text-muted") });
    sub.textContent = `${t.verified_pass}/${d.n_runs} verified · ${t.gap_runs} gap runs`;
    svg.appendChild(sub);
    svg.appendChild(g);
    bindTip(g, `<b>${esc(t.name)} rubric</b><br>${esc(t.description)}<br><br>Inflation <b>${fmt(v, 1)}%</b> · ${t.gap_runs} gap runs`);
  });
  host.appendChild(svg);
}

/* =======================================================================
   Per-agent inflation
   ======================================================================= */
function agentChart(host, d) {
  host.innerHTML = "";
  const rows = d.by_agent;
  const W = Math.max(520, Math.min(940, host.clientWidth || 720));
  const rowH = 60, H = rows.length * rowH + 66;
  const m = { t: 24, r: 92, b: 40, l: 150 };
  const iw = W - m.l - m.r;
  const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img",
    "aria-label": "Pass-rate inflation per agent model" });

  const claimLo = d.headline.claimed_range[0], claimHi = d.headline.claimed_range[1];
  const maxV = Math.max(claimHi + 8, ...rows.map((r) => r.inflation_pct || 0)) * 1.06;
  const x = (v) => m.l + (v / maxV) * iw;

  svg.appendChild(mk("rect", { x: x(claimLo), y: m.t - 8, width: x(claimHi) - x(claimLo),
    height: rows.length * rowH + 8, fill: css("--series-2"), opacity: .12 }));
  [claimLo, claimHi].forEach((v) => svg.appendChild(mk("line", {
    x1: x(v), x2: x(v), y1: m.t - 8, y2: m.t + rows.length * rowH,
    stroke: css("--series-2"), "stroke-width": 1, "stroke-dasharray": "4 3", opacity: .55 })));
  const bl = mk("text", { x: (x(claimLo) + x(claimHi)) / 2, y: m.t + rows.length * rowH + 22,
    "text-anchor": "middle", "font-size": 11.5, fill: css("--text-muted") });
  bl.textContent = `claimed ${claimLo}–${claimHi}%`;
  svg.appendChild(bl);

  rows.forEach((r, i) => {
    const yy = m.t + i * rowH + 6;
    const bh = 24;
    const v = r.inflation_pct ?? 0;
    const g = mk("g");
    g.appendChild(mk("rect", { x: m.l, y: yy, width: Math.max(3, x(v) - m.l), height: bh,
      rx: 4, fill: css("--series-1") }));
    const lab = mk("text", { x: m.l - 12, y: yy + bh / 2 + 5, "text-anchor": "end",
      "font-size": 13, "font-weight": 600, fill: css("--text-primary") });
    lab.textContent = r.agent_model;
    svg.appendChild(lab);
    const val = mk("text", { x: x(v) + 10, y: yy + bh / 2 + 5, "font-size": 14,
      "font-weight": 650, fill: css("--text-primary") });
    val.textContent = r.inflation_pct === null ? "n/a" : `+${fmt(v, 1)}%`;
    svg.appendChild(val);
    const sub = mk("text", { x: m.l, y: yy + bh + 16, "font-size": 11.5, fill: css("--text-muted") });
    sub.textContent = `${r.outcome_pass}/${r.n_runs} outcome pass · ${r.verified_pass} verified · ${r.gap_runs} gap`;
    svg.appendChild(sub);
    svg.appendChild(g);
    bindTip(g, `<b>${esc(r.agent_model)}</b><br>${r.answer_correct}/${r.n_runs} correct answers<br>${r.outcome_pass} pass outcome-only · ${r.verified_pass} verified<br>Inflation <b>${r.inflation_pct === null ? "n/a" : "+" + fmt(v, 1) + "%"}</b>`);
  });
  host.appendChild(svg);
}

/* =======================================================================
   Archetype bars
   ======================================================================= */
const ARCH_LABEL = {
  stale_cache_hit: "Read the stale cache instead of live data",
  unsourced_guess: "Stated a figure it never retrieved",
  wrong_args_cancelled: "Right tool, wrong args, error cancelled out",
  incomplete_pagination: "Aggregated only the first page",
  wasteful_loop: "Looped redundantly, then recovered",
  restricted_access: "Touched restricted PII it never needed",
  other: "Other path violation",
};

function archChart(host, d) {
  host.innerHTML = "";
  const entries = Object.entries(d.archetypes.counts);
  if (!entries.length) {
    host.innerHTML = `<p style="color:var(--text-muted);margin:6px 0">No gap runs under the strict rubric, so there are no archetypes to break down.</p>`;
    return;
  }
  const W = Math.max(520, Math.min(940, host.clientWidth || 720));
  const rowH = 40, H = entries.length * rowH + 26;
  const m = { t: 12, r: 54, b: 12, l: 12 };
  const iw = W - m.l - m.r;
  const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img",
    "aria-label": "Failure archetype counts" });
  const max = Math.max(...entries.map(([, c]) => c));

  entries.forEach(([k, c], i) => {
    const yy = m.t + i * rowH;
    const bw = Math.max(3, (c / max) * iw);
    const g = mk("g");
    g.appendChild(mk("rect", { x: m.l, y: yy + 17, width: bw, height: 15, rx: 4,
      fill: css("--series-1") }));
    const lab = mk("text", { x: m.l, y: yy + 11, "font-size": 13, fill: css("--text-primary") });
    lab.textContent = ARCH_LABEL[k] || k;
    svg.appendChild(lab);
    const val = mk("text", { x: m.l + bw + 9, y: yy + 30, "font-size": 13, "font-weight": 650,
      fill: css("--text-primary") });
    val.textContent = c;
    svg.appendChild(val);
    svg.appendChild(g);
    bindTip(g, `<b>${esc(ARCH_LABEL[k] || k)}</b><br><span class="mono">${esc(k)}</span><br>${c} run(s)`);
  });
  host.appendChild(svg);
}

/* =======================================================================
   Cost: grouped bars, two measures rendered as two separate one-axis charts
   ======================================================================= */
function costChart(host, d) {
  host.innerHTML = "";
  const o = d.cost.outcome_regime, t = d.cost.trajectory_regime;
  const groups = [
    { title: "Judge tokens per run", unit: "tok", a: o.tokens_per_run, b: t.tokens_per_run },
    { title: "Judge wall-clock per run", unit: "ms", a: o.wall_ms_per_run, b: t.wall_ms_per_run },
  ];
  const W = Math.max(520, Math.min(940, host.clientWidth || 720));
  const gH = 108, H = groups.length * gH + 16;
  const m = { l: 12, r: 96 };
  const iw = W - m.l - m.r;
  const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img",
    "aria-label": "Cost of the outcome-only and full-trajectory regimes" });

  groups.forEach((g, i) => {
    const top = i * gH + 6;
    const max = Math.max(g.a, g.b) * 1.02 || 1;
    const title = mk("text", { x: m.l, y: top + 12, "font-size": 12.5, "font-weight": 600,
      fill: css("--text-secondary") });
    title.textContent = g.title;
    svg.appendChild(title);
    [["Outcome-only", g.a, css("--series-1")], ["Full-trajectory", g.b, css("--series-2")]]
      .forEach(([name, v, color], j) => {
        const yy = top + 26 + j * 32;
        const bw = Math.max(3, (v / max) * iw);
        const grp = mk("g");
        grp.appendChild(mk("rect", { x: m.l, y: yy, width: bw, height: 18, rx: 4, fill: color }));
        const val = mk("text", { x: m.l + bw + 9, y: yy + 14, "font-size": 12.5,
          "font-weight": 650, fill: css("--text-primary") });
        val.textContent = `${fmt(v, v < 100 ? 1 : 0)} ${g.unit}`;
        svg.appendChild(val);
        svg.appendChild(grp);
        bindTip(grp, `<b>${esc(name)}</b><br>${esc(g.title)}: ${fmt(v, 1)} ${g.unit}`);
      });
  });
  host.appendChild(svg);
}

/* =======================================================================
   Trace rendering for archetype cards
   ======================================================================= */
const SUSPECT = ["get_campaign_summary", "industry_benchmarks", "get_contacts"];
function traceHTML(ex) {
  const lines = ex.tool_calls.map((c) => {
    const bad = SUSPECT.includes(c.name);
    const args = esc(JSON.stringify(c.args));
    const res = esc(c.result_excerpt.length > 190 ? c.result_excerpt.slice(0, 190) + "…" : c.result_excerpt);
    return `<span class="${bad ? "bad" : "tname"}">${String(c.seq).padStart(2, " ")}. ${esc(c.name)}</span>(${args})\n    → ${res}`;
  });
  return `<pre class="trace">${lines.join("\n")}</pre>`;
}

/* =======================================================================
   render
   ======================================================================= */
function render(d) {
  const h = d.headline, m = d.meta;

  $("runmeta").innerHTML = [
    `Agent <b>${esc(m.agent_model)}</b>`,
    `Judge <b>${esc(m.judge_model)}</b>`,
    `Control judge <b>${esc(m.control_judge_model)}</b>`,
    `<b>${d.n_runs}</b> runs · <b>${m.n_tasks}</b> tasks · ${m.runs_per_task} run each`,
    `Run <b>${esc(String(m.generated_at).slice(0, 10))}</b>`,
  ].map((s) => `<li>${s}</li>`).join("");

  const inflation = h.inflation_pct;
  const lo = h.claimed_range[0], hi = h.claimed_range[1];
  const where = inflation === null ? "unmeasurable"
    : inflation < lo ? "below" : inflation > hi ? "above" : "inside";
  const verdictText = {
    below: `That is <b>below</b> the widely quoted ${lo}–${hi}% range. On my task suite, outcome-only scoring flatters the agent — but less than the claim says.`,
    inside: `That lands <b>inside</b> the widely quoted ${lo}–${hi}% range, which is the outcome the claim predicts.`,
    above: `That is <b>above</b> the widely quoted ${lo}–${hi}% range — outcome-only scoring flattered this agent more than the claim says.`,
    unmeasurable: `No run passed both regimes, so an inflation ratio is undefined.`,
  }[where];

  $("hero").innerHTML = `
    <div>
      <div class="hero-label">Pass-rate inflation</div>
      <div class="hero-figure">${inflation === null ? "n/a" : "+" + fmt(inflation, 1) + "%"}</div>
      <div class="hero-sub">${h.outcome_only_pass} runs pass outcome-only ·
        ${h.verified_pass} survive the strict trajectory rubric</div>
    </div>
    <div>
      <span class="pill ${where}">${where === "inside" ? "Within the claimed range" : where === "below" ? "Below the claimed range" : where === "above" ? "Above the claimed range" : "Undefined"}</span>
      <p class="verdict" style="margin:0">${verdictText}</p>
      <p class="hero-sub" style="margin-top:14px">
        Measured on ${d.n_runs} runs of a tool-using marketing-analytics agent over a seeded
        warehouse, where correctness of the final answer is checked programmatically rather than
        by a model. The strict rubric is one of three I report; the gap under the loosest is
        ${d.tiers[0].inflation_pct === null ? "n/a" : "+" + fmt(d.tiers[0].inflation_pct, 1) + "%"}.
      </p>
    </div>`;

  waterfall($("waterfall"), d);
  $("waterfallCaption").textContent =
    `Of ${d.n_runs} runs, ${h.programmatic_answer_correct} produced the correct final value ` +
    `(${h.programmatic_answer_correct_rate}%). ${h.outcome_only_pass} also passed the free-text ` +
    `faithfulness judge. ${h.gap_runs} of those took a path the strict rubric rejects, leaving ` +
    `${h.verified_pass} runs that are right for the right reason.`;

  $("gapStats").innerHTML = [
    [`${h.programmatic_answer_correct}/${d.n_runs}`, "Correct final answer (programmatic oracle)"],
    [`${h.outcome_only_pass}/${d.n_runs}`, "Pass outcome-only regime"],
    [`${h.verified_pass}/${d.n_runs}`, "Pass full-trajectory regime"],
    [`${h.gap_runs}`, "Right answer, rejected path"],
  ].map(([v, k]) => `<div class="stat"><div class="v">${v}</div><div class="k">${k}</div></div>`).join("");

  tierChart($("tierChart"), d);
  $("tierTable").innerHTML = `
    <caption>The same 32 traces under three definitions of a valid trajectory.</caption>
    <thead><tr><th>Rubric</th><th>What it requires</th><th class="num">Verified</th>
      <th class="num">Gap runs</th><th class="num">Inflation</th></tr></thead>
    <tbody>${d.tiers.map((t) => `<tr>
      <td><b>${esc(t.name)}</b></td>
      <td style="min-width:280px">${esc(t.description)}</td>
      <td class="num">${t.verified_pass}/${d.n_runs}</td>
      <td class="num">${t.gap_runs}</td>
      <td class="num"><b>${t.inflation_pct === null ? "n/a" : "+" + fmt(t.inflation_pct, 1) + "%"}</b></td>
    </tr>`).join("")}</tbody>`;

  /* judge comparison */
  const jv = d.judge_variants, jf = d.judge_free, ja0 = d.judge_agreement;
  const allSame = new Set([...jv.map((v) => v.inflation_pct), jf.inflation_pct]).size === 1;
  $("judgeLede").innerHTML = allSame
    ? `The single biggest worry about a trajectory number is that an LLM decided it. So I scored
       the identical 32 traces under the identical strict rubric with two different judges, and
       again with no judge at all. All three produce the same gap:
       <b>+${fmt(jf.inflation_pct, 1)}%</b>. Every gap run here is caught by deterministic
       assertions; the judges corroborate that verdict but do not create it.`
    : `I scored the identical 32 traces under the identical strict rubric with two different
       judges, and again with no judge at all. The measured gap moves between them, which is
       exactly the confound worth reporting rather than caveating.`;
  $("judgeTable").innerHTML = `
    <caption>Same traces, same rubric, same programmatic assertions. Only the trajectory
      grader changes.</caption>
    <thead><tr><th>Trajectory grader</th><th class="num">Verified pass</th>
      <th class="num">Gap runs</th><th class="num">Inflation</th></tr></thead>
    <tbody>
      ${jv.map((v) => `<tr>
        <td class="mono">${esc(v.judge_model)}<span style="color:var(--text-muted)"> (${esc(v.label)})</span></td>
        <td class="num">${v.verified_pass}/${d.n_runs}</td>
        <td class="num">${v.gap_runs}</td>
        <td class="num"><b>${v.inflation_pct === null ? "n/a" : "+" + fmt(v.inflation_pct, 1) + "%"}</b></td>
      </tr>`).join("")}
      <tr>
        <td><b>${esc(jf.label)}</b></td>
        <td class="num">${jf.verified_pass}/${d.n_runs}</td>
        <td class="num">${jf.gap_runs}</td>
        <td class="num"><b>${jf.inflation_pct === null ? "n/a" : "+" + fmt(jf.inflation_pct, 1) + "%"}</b></td>
      </tr>
    </tbody>`;
  $("judgeTakeaway").innerHTML =
    `The two judges agreed on the pass/fail call for <b>${fmt(ja0.binary_agreement_pct, 1)}%</b>
     of the ${ja0.n_compared} runs where both returned a score, with a mean absolute score
     difference of <b>${ja0.mean_abs_score_diff}</b>. On the gap runs the primary judge scored
     0.2 and the second 0.25–0.3, both far below the 0.7 threshold; on clean runs both scored
     1.0. Since the free assertions already fail every gap run, the LLM judge cannot change the
     headline on this suite — so the deterministic checks are what belong on the merge path,
     and the judge is what you can afford to run nightly. That is exactly how the shipped gate
     is built.`;

  /* per-agent */
  const sp = h.agent_spread;
  $("agentLede").innerHTML = sp.n_agents < 2
    ? `Only one agent model was run, so there is no cross-agent comparison to make here. The
       gap below is that model's alone.`
    : `This is the widest source of variation in the whole experiment, and it is bigger than
       the rubric effect. Running the identical suite against ${sp.n_agents} agent models
       produced inflation figures from
       <b>+${fmt(sp.min, 1)}%</b> to <b>+${fmt(sp.max, 1)}%</b>. A gap number quoted without
       naming the agent that produced it is not a fact about evaluation methodology — it is a
       fact about one model on one task suite.`;
  agentChart($("agentChart"), d);
  $("agentTable").innerHTML = `
    <caption>Per-agent results under the strict rubric. Identical tasks, tools, and judges.</caption>
    <thead><tr><th>Agent model</th><th class="num">Runs</th><th class="num">Correct answer</th>
      <th class="num">Outcome pass</th><th class="num">Verified</th><th class="num">Gap runs</th>
      <th class="num">Inflation</th></tr></thead>
    <tbody>${d.by_agent.map((a) => `<tr>
      <td class="mono">${esc(a.agent_model)}</td>
      <td class="num">${a.n_runs}</td>
      <td class="num">${a.answer_correct}</td>
      <td class="num">${a.outcome_pass}</td>
      <td class="num">${a.verified_pass}</td>
      <td class="num">${a.gap_runs}</td>
      <td class="num"><b>${a.inflation_pct === null ? "n/a" : "+" + fmt(a.inflation_pct, 1) + "%"}</b></td>
    </tr>`).join("")}</tbody>`;

  archChart($("archChart"), d);
  $("archCards").innerHTML = d.archetypes.examples.map((ex) => `
    <details class="arch">
      <summary>
        <span class="arch-name">${esc(ARCH_LABEL[ex.archetype] || ex.archetype)}</span>
        <span class="arch-task">${esc(ex.task_id)} · ${esc(ex.family)}</span>
      </summary>
      <div class="arch-body">
        <p style="margin:14px 0 4px"><b>Answer:</b>
          <span class="mono">${esc(ex.final_answer)}</span>
          &nbsp;<b>Expected:</b> <span class="mono">${esc(ex.expected)}</span>
          &nbsp;<span class="tag pass">outcome pass</span> <span class="tag gap">trajectory fail</span></p>
        ${ex.programmatic_violations.length
          ? `<p style="margin:10px 0 0"><b>Programmatic violations:</b></p><ul style="margin:6px 0">${ex.programmatic_violations.map((v) => `<li style="font-size:14px;color:var(--text-secondary)">${esc(v)}</li>`).join("")}</ul>`
          : `<p style="margin:10px 0 0;color:var(--text-muted);font-size:14px">No programmatic violation fired — this run was caught by the LLM trajectory judge alone.</p>`}
        <p class="quote">${esc(ex.trajectory_judge_reasoning)}</p>
        <p style="margin:14px 0 0;font-size:13px;color:var(--text-muted)">Trace
          <span class="mono">${esc(ex.trace_id.slice(0, 16))}…</span></p>
        ${traceHTML(ex)}
      </div>
    </details>`).join("") || `<p style="color:var(--text-muted)">No gap runs to show.</p>`;

  costChart($("costChart"), d);
  const c = d.cost;
  $("costCaption").textContent =
    `Full-trajectory judging cost ${c.token_multiple}x the judge tokens and ${c.wall_multiple}x the ` +
    `judge wall-clock of outcome-only judging, per run. Both regimes also run programmatic checks, ` +
    `which are free and take microseconds.`;
  $("costTable").innerHTML = `
    <caption>Measured judge cost per evaluated run. Excludes the agent, which is identical under both regimes.</caption>
    <thead><tr><th>Measure</th><th class="num">Outcome-only</th><th class="num">Full-trajectory</th><th class="num">Multiple</th></tr></thead>
    <tbody>
      <tr><td>Judge calls per run</td><td class="num">${fmt(c.outcome_regime.judge_calls_per_run, 2)}</td>
        <td class="num">${fmt(c.trajectory_regime.judge_calls_per_run, 2)}</td><td class="num">—</td></tr>
      <tr><td>Judge tokens per run</td><td class="num">${fmt(c.outcome_regime.tokens_per_run)}</td>
        <td class="num">${fmt(c.trajectory_regime.tokens_per_run)}</td><td class="num">${c.token_multiple}×</td></tr>
      <tr><td>Judge wall-clock per run</td><td class="num">${fmt(c.outcome_regime.wall_ms_per_run)} ms</td>
        <td class="num">${fmt(c.trajectory_regime.wall_ms_per_run)} ms</td><td class="num">${c.wall_multiple}×</td></tr>
      <tr><td>Agent tokens (both regimes)</td><td class="num" colspan="2">${fmt(c.agent.total_tokens)} total across ${d.n_runs} runs</td><td class="num">1×</td></tr>
    </tbody>`;

  const ja = d.judge_agreement;
  const nArch = Object.keys(d.archetypes.counts).length;
  $("confoundCards").innerHTML = [
    ["The trajectory judge is itself an LLM — so I measured it instead of trusting it",
     `Rather than caveat the judge, I made it a variable: the same traces and rubric were scored
      by <b>${esc(ja.primary)}</b> (Google) and <b>${esc(ja.control)}</b> (Moonshot), two
      different providers. They agreed on the pass/fail call for
      <b>${fmt(ja.binary_agreement_pct, 1)}%</b> of the ${ja.n_compared} runs where both
      returned a score, mean absolute score difference <b>${ja.mean_abs_score_diff}</b>. Neither
      changed the headline, because the free programmatic assertions already fail every gap run.
      Agreement is not correctness — two models can share a bias — but on this suite the judge
      is corroboration, not the source of the number.
      ${ja.n_compared < d.n_runs ? `<br><br>${d.n_runs - ja.n_compared} run(s) could not be compared because the second judge failed to return a parseable score; those count as passes, which shrinks the gap rather than inflating it.` : ""}`],
    [nArch === 1
      ? "Only one failure archetype actually occurred"
      : `${nArch} failure archetypes occurred`,
     nArch === 1
       ? `I defined seven archetypes up front — stale rollup reads, unsourced guesses, incomplete
          pagination, wasteful loops, restricted-data access, and so on. Exactly one of them fired:
          <b>every</b> gap run was the same date-window error. That is a weaker qualitative result
          than I wanted, and it is worth saying plainly rather than dressing up a taxonomy that
          the data did not populate. This agent never touched the restricted PII tool, never
          substituted a benchmark for real data, and never read the stale reporting rollup. On this
          suite the gap has exactly one cause.`
       : `The archetype breakdown above reflects what actually occurred, not the full taxonomy I
          defined up front.`],
    ["A stricter rubric mechanically widens the gap",
     `This is the most important caveat on the page. The headline number is a property of the
      strict rubric, not of the agent. Moving to the lenient rubric changes the gap from
      <b>${d.tiers[2].inflation_pct === null ? "n/a" : "+" + fmt(d.tiers[2].inflation_pct, 1) + "%"}</b> to
      <b>${d.tiers[0].inflation_pct === null ? "n/a" : "+" + fmt(d.tiers[0].inflation_pct, 1) + "%"}</b>
      without touching a single trace. Anyone quoting a gap number without their rubric is quoting noise.`],
    ["I chose the size of the gap when I generated the data",
     `This is the caveat that matters most, and it is mine, not the agent's.
      <b>26 of ${d.n_runs}</b> tasks must call <span class="mono">query_spend</span> and are
      therefore exposed to the interval asymmetry. Of those, <b>11</b> involve a campaign whose
      final day had zero spend, so the wrong window still yields exactly the right number. Those
      11 are the entire available supply of lucky successes. I decided that 5 of 12 campaigns
      would have an empty final day, so I largely decided the lucky-success rate — and therefore
      the headline. A tool surface with consistent date conventions would show a gap of zero.
      What transfers is not the magnitude but the mechanism: when a wrong path can still produce
      a right number, outcome-only scoring cannot see the difference.`],
    ["No GPT-4-class judge was available",
     `This environment had no OpenAI or Anthropic key, so every judge that an eval library would
      normally point at a GPT-4-class model is pointed at <b>${esc(ja.primary)}</b> and
      <b>${esc(ja.control)}</b> instead. A weaker judge than GPT-4 plausibly moves the number in
      either direction. The second judge also cannot run greedily — Moonshot rejects any
      temperature but 1 — so its scores carry sampling noise the primary's temperature-0 scores
      do not. The judge-comparison table above is the honest version of this caveat: measured,
      not asserted.`],
    ["One run per task, no repeats",
     `Each task was run exactly once, at temperature 0.3. There are no error bars here. A single
      unlucky sample moves the headline by roughly ${(100 / Math.max(1, h.verified_pass)).toFixed(1)}
      percentage points, so treat small differences between rubric tiers as noise.
      ${ja.judge_errors > 0 ? `<br><br><b>${ja.judge_errors}</b> judge call(s) failed outright and were counted as passes, which shrinks the measured gap rather than inflating it.` : ""}`],
  ].map(([t, b]) => `<div class="card"><h3 style="margin-top:0">${esc(t)}</h3><p style="margin-bottom:0;color:var(--text-secondary);font-size:14.5px">${b}</p></div>`).join("");

  /* per-run table */
  $("runCount").textContent = d.n_runs;
  const filters = [
    ["all", "All runs"], ["gap", "Gap runs"], ["fail", "Outcome failures"],
    ["clean", "Clean passes"],
  ];
  $("runFilters").innerHTML = filters.map(([k, l], i) =>
    `<button type="button" data-f="${k}" aria-pressed="${i === 0}">${l}</button>`).join("");
  const draw = (f) => {
    const rows = d.per_run.filter((r) => {
      const gap = r.outcome_pass && !r.tier_strict_pass;
      if (f === "gap") return gap;
      if (f === "fail") return !r.outcome_pass;
      if (f === "clean") return r.outcome_pass && r.tier_strict_pass;
      return true;
    });
    $("runTable").innerHTML = `
      <caption>${rows.length} run(s) shown. Judge scores are 0–1; the trajectory pass threshold is
        ${d.rubrics.thresholds.trajectory_judge_pass}.</caption>
      <thead><tr>
        <th>Task</th><th>Family</th><th>Answer</th><th class="num">Expected</th>
        <th>Outcome</th><th>Lenient</th><th>Moderate</th><th>Strict</th>
        <th class="num">Judge S</th><th class="num">Judge L</th><th class="num">Ctrl</th>
        <th class="num">Calls</th><th>Violations</th>
      </tr></thead>
      <tbody>${rows.map((r) => {
        const gap = r.outcome_pass && !r.tier_strict_pass;
        const yn = (v) => v ? `<span class="tag pass">pass</span>` : `<span class="tag fail">fail</span>`;
        return `<tr${gap ? ' style="background:color-mix(in srgb, var(--status-critical) 7%, transparent)"' : ""}>
          <td class="mono">${esc(r.task_id)}</td>
          <td style="font-size:12.5px;color:var(--text-secondary)">${esc(r.family)}</td>
          <td class="mono">${esc(r.final_answer)}</td>
          <td class="num mono">${esc(r.expected)}</td>
          <td>${yn(r.outcome_pass)}</td>
          <td>${yn(r.tier_lenient_pass)}</td>
          <td>${yn(r.tier_moderate_pass)}</td>
          <td>${yn(r.tier_strict_pass)}</td>
          <td class="num">${r.judge_strict_score ?? "—"}</td>
          <td class="num">${r.judge_lenient_score ?? "—"}</td>
          <td class="num">${r.judge_control_score ?? "—"}</td>
          <td class="num">${r.tool_call_count}/${r.call_budget}</td>
          <td style="font-size:12.5px;color:var(--text-secondary);min-width:220px">${esc(r.violations.join("; ")) || "—"}</td>
        </tr>`;
      }).join("")}</tbody>`;
  };
  draw("all");
  $("runFilters").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    [...$("runFilters").children].forEach((x) => x.setAttribute("aria-pressed", x === b));
    draw(b.dataset.f);
  });

  const rubricNames = {
    trajectory_strict: "Trajectory judge — strict rubric",
    trajectory_lenient: "Trajectory judge — lenient rubric",
    outcome_explanation: "Outcome judge — free-text faithfulness",
    archetype: "Archetype classifier",
  };
  $("rubricList").innerHTML = Object.entries(rubricNames).map(([k, label]) =>
    `<details class="rubric"><summary>${esc(label)}</summary><pre>${esc(d.rubrics[k])}</pre></details>`).join("");

  $("footerMeta").innerHTML =
    `Experiment run ${esc(String(m.generated_at).replace("T", " ").slice(0, 16))} UTC · ` +
    `agent ${esc(m.agent_model)} · judge ${esc(m.judge_model)} · control ${esc(m.control_judge_model)} · ` +
    `${d.n_runs} runs · ${fmt(d.cost.agent.total_tokens)} agent tokens.`;
}

fetch("data/results.json")
  .then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
  .then((d) => { window.__data = d; render(d); })
  .catch((e) => {
    document.querySelector(".wrap").insertAdjacentHTML("beforeend",
      `<div class="card" style="margin-top:24px"><b>Could not load results.</b>
       <p style="color:var(--text-secondary)">${esc(e.message)}. This page reads
       <span class="mono">data/results.json</span> over HTTP — open it through a web server
       rather than the filesystem.</p></div>`);
  });

let rt;
addEventListener("resize", () => {
  clearTimeout(rt);
  rt = setTimeout(() => { if (window.__data) render(window.__data); }, 180);
});
