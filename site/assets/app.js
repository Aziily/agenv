// Interactive motion engine & UI controller for the agpkg documentation site.
(() => {
  const DATA = window.AGPKG_SITE_DATA;
  if (!DATA) return;

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const prefersReducedMotion = () =>
    Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  // ---------- Theme Toggle ----------
  const themeBtn = $("#themeToggleBtn");
  const applyTheme = (theme) => {
    document.documentElement.setAttribute("data-theme", theme);
    if (themeBtn) themeBtn.textContent = theme === "dark" ? "☀️ Light" : "🌙 Dark";
    try {
      localStorage.setItem("agpkg-docs-theme", theme);
    } catch {
      // ignore storage restrictions
    }
  };
  let savedTheme = "dark";
  try {
    savedTheme = localStorage.getItem("agpkg-docs-theme") || "dark";
  } catch {
    savedTheme = "dark";
  }
  applyTheme(savedTheme);
  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme");
      applyTheme(cur === "dark" ? "light" : "dark");
    });
  }

  // ---------- Smooth Jump Tabs ----------
  $$(".top-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$(".top-tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const target = $(btn.dataset.jump);
      if (target) target.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth" });
    });
  });

  // ---------- Copy Buttons ----------
  $$(".copy-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const el = document.getElementById(btn.dataset.copyTarget);
      if (!el) return;
      try {
        await navigator.clipboard.writeText(el.textContent.trim());
        const prev = btn.textContent;
        btn.textContent = "✓ Copied";
        setTimeout(() => (btn.textContent = prev), 1400);
      } catch {
        btn.textContent = "Copy failed";
      }
    });
  });

  // ---------- 0. Synchronized Hero Metric Count-Up (One-Shot on Viewport Entry) ----------
  function formatMetric(val, decimals, suffix) {
    const fixed = decimals > 0 ? val.toFixed(decimals) : String(Math.round(val));
    return `${fixed}${suffix || ""}`;
  }

  function runHeroCountUp() {
    const container = $("#heroStats");
    if (!container) return;
    const nums = $$("[data-count]", container);
    if (!nums.length) return;

    const snapFinal = () => {
      nums.forEach((el) => {
        const to = parseFloat(el.dataset.count || "0");
        const decimals = parseInt(el.dataset.decimals || "0", 10);
        const suffix = el.dataset.suffix || "";
        el.textContent = formatMetric(to, decimals, suffix);
      });
    };

    if (prefersReducedMotion()) {
      snapFinal();
      return;
    }

    let triggered = false;
    const startAnimation = () => {
      if (triggered) return;
      triggered = true;
      const duration = 780;
      const start = performance.now();
      const specs = nums.map((el) => ({
        el,
        from: el.dataset.countFrom !== undefined ? parseFloat(el.dataset.countFrom) : 0,
        to: parseFloat(el.dataset.count || "0"),
        decimals: parseInt(el.dataset.decimals || "0", 10),
        suffix: el.dataset.suffix || "",
      }));

      const tick = (now) => {
        const raw = Math.min(1, (now - start) / duration);
        const eased = 1 - Math.pow(1 - raw, 3);
        specs.forEach((s) => {
          const cur = s.from + (s.to - s.from) * eased;
          s.el.textContent = formatMetric(cur, s.decimals, s.suffix);
        });
        if (raw < 1) {
          requestAnimationFrame(tick);
        } else {
          snapFinal();
        }
      };
      requestAnimationFrame(tick);
    };

    const obs = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          startAnimation();
          obs.disconnect();
        }
      },
      { threshold: 0.25 }
    );
    obs.observe(container);
  }

  runHeroCountUp();

  // ---------- 0b. Interactive Animated Hero Mental Model (agpkg-overview Verification Trace) ----------
  const HERO_STEPS = [
    {
      idx: 0,
      title: "1 / 3 · HOST SESSION",
      caption:
        "<strong>Host Session</strong> — Thin project-local bootloader across Claude, Codex, DSH, and Antigravity. Main peak stays flat at <code>13.8k</code> median with <code>0</code> MCP/skill bloat and <code>0</code> global dotfile edits.",
    },
    {
      idx: 1,
      title: "2 / 3 · ENV + SANDBOX",
      caption:
        "<strong>Env + Sandbox</strong> — Pinned 40-char SHA checkout in <code>$AGPKG_HOME/envs/</code>, detached <code>git-worktree</code>, physical <code>hidden_paths</code> strip + git-history seal, and native OS sandbox (Seatbelt <code>6/6</code> denies / Linux <code>bwrap</code>).",
    },
    {
      idx: 2,
      title: "3 / 3 · VERIFIED PATCH",
      caption:
        "<strong>Verified Patch</strong> — Outside the sandbox, host <code>agpkg verify</code> checks <code>O_NOFOLLOW</code> SHA-256 hashes (<code>5/5</code> probes blocked, exit <code>5</code> on 1-byte tamper) before fail-closed <code>git apply --check</code> with <code>0</code> debris.",
    },
  ];

  (function initHeroMentalModel() {
    const host = $("#heroOverviewSvgHost");
    if (!host) return;
    const captionEl = $("#heroOverviewCaption");
    const counterEl = $("#heroOverviewCounter");
    const replayBtn = $("#heroReplayBtn");
    const stepBtn = $("#heroStepBtn");

    host.innerHTML = `
      <svg viewBox="0 0 1120 310" role="img" aria-label="Interactive agpkg overview: Host Session to Env + Sandbox to Verified Patch">
        <!-- Step 1: Host Session -->
        <g class="hm-step" data-hm-step="0" tabindex="0" role="button" aria-label="Step 1: Host Session">
          <rect class="hm-step-box" x="24" y="24" width="312" height="262" rx="20" fill="var(--svg-node-bg)" stroke="var(--svg-node-stroke)" stroke-width="1.6"/>
          <rect x="112" y="56" width="136" height="92" rx="14" fill="#0F172A" stroke="rgba(148,163,184,0.28)" stroke-width="1.2"/>
          <circle cx="132" cy="74" r="4" fill="#475569"/>
          <circle cx="146" cy="74" r="4" fill="#475569"/>
          <circle cx="160" cy="74" r="4" fill="#475569"/>
          <line x1="112" y1="88" x2="248" y2="88" stroke="#1E293B" stroke-width="1.5"/>
          <polyline points="138,106 154,118 138,130" fill="none" stroke="#10B981" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
          <line x1="166" y1="130" x2="196" y2="130" stroke="#F8FAFC" stroke-width="4" stroke-linecap="round"/>
          <!-- 4 Harness Dots -->
          <circle cx="138" cy="168" r="5" fill="var(--svg-emerald-bg)" stroke="var(--emerald)" stroke-width="1.8"/>
          <circle cx="138" cy="168" r="2" fill="var(--emerald)"/>
          <circle cx="166" cy="168" r="5" fill="var(--svg-emerald-bg)" stroke="var(--emerald)" stroke-width="1.8"/>
          <circle cx="166" cy="168" r="2" fill="var(--emerald)"/>
          <circle cx="194" cy="168" r="5" fill="var(--svg-emerald-bg)" stroke="var(--emerald)" stroke-width="1.8"/>
          <circle cx="194" cy="168" r="2" fill="var(--emerald)"/>
          <circle cx="222" cy="168" r="5" fill="var(--svg-emerald-bg)" stroke="var(--emerald)" stroke-width="1.8"/>
          <circle cx="222" cy="168" r="2" fill="var(--emerald)"/>
          <text x="180" y="210" text-anchor="middle" fill="var(--text-strong)" font-size="21" font-weight="700">Host Session</text>
          <rect x="92" y="228" width="176" height="32" rx="16" fill="var(--svg-inner-bg)" stroke="var(--svg-node-stroke)"/>
          <text x="180" y="248" text-anchor="middle" fill="var(--text)" font-size="12" font-weight="700" font-family="monospace">O(1) ctx · 0 MCP</text>
        </g>

        <!-- Trace Connector 1 -->
        <line x1="346" y1="155" x2="386" y2="155" stroke="var(--svg-grid-outer)" stroke-width="3" stroke-linecap="round"/>
        <path id="hmTrace1" class="hm-trace-path" style="--path-len:48;" d="M 346 155 L 386 155" stroke="var(--text-muted)" stroke-width="3.4"/>
        <polygon id="hmHead1" class="hm-arrow-head" points="384,148 398,155 384,162" fill="var(--text-muted)"/>

        <!-- Step 2: Env + Sandbox -->
        <g class="hm-step" data-hm-step="1" tabindex="0" role="button" aria-label="Step 2: Env + Sandbox">
          <rect class="hm-step-box" x="404" y="24" width="312" height="262" rx="20" fill="var(--svg-emerald-bg)" stroke="var(--emerald)" stroke-width="2" stroke-dasharray="8 6"/>
          <path d="M 560 54 L 614 73 L 614 116 C 614 150 589 170 560 182 C 531 170 506 150 506 116 L 506 73 Z" fill="var(--svg-node-bg)" stroke="var(--emerald)" stroke-width="3" stroke-linejoin="round"/>
          <polygon points="560,88 588,103 560,118 532,103" fill="var(--svg-emerald-bg)" stroke="var(--emerald-ink)" stroke-width="2" stroke-linejoin="round"/>
          <polygon points="532,103 560,118 560,148 532,133" fill="rgba(16,185,129,0.34)" stroke="var(--emerald-ink)" stroke-width="2" stroke-linejoin="round"/>
          <polygon points="588,103 560,118 560,148 588,133" fill="var(--emerald)" stroke="var(--emerald-ink)" stroke-width="2" stroke-linejoin="round"/>
          <text x="560" y="210" text-anchor="middle" fill="var(--emerald-ink)" font-size="21" font-weight="700">Env + Sandbox</text>
          <rect x="452" y="228" width="216" height="32" rx="16" fill="var(--svg-node-bg)" stroke="var(--emerald-border)"/>
          <text x="560" y="248" text-anchor="middle" fill="var(--emerald-ink)" font-size="12" font-weight="700" font-family="monospace">worktree · Seatbelt/bwrap</text>
        </g>

        <!-- Trace Connector 2 (Emerald Verification Path) -->
        <line x1="726" y1="155" x2="766" y2="155" stroke="var(--svg-grid-outer)" stroke-width="3" stroke-linecap="round"/>
        <path id="hmTrace2" class="hm-trace-path" style="--path-len:48;" d="M 726 155 L 766 155" stroke="var(--emerald)" stroke-width="3.6"/>
        <polygon id="hmHead2" class="hm-arrow-head" points="764,148 778,155 764,162" fill="var(--emerald)"/>

        <!-- Step 3: Verified Patch -->
        <g class="hm-step" data-hm-step="2" tabindex="0" role="button" aria-label="Step 3: Verified Patch">
          <rect class="hm-step-box" x="784" y="24" width="312" height="262" rx="20" fill="var(--svg-node-bg)" stroke="var(--emerald)" stroke-width="2"/>
          <rect x="890" y="54" width="92" height="110" rx="14" fill="var(--svg-inner-bg)" stroke="var(--svg-node-stroke)" stroke-width="2"/>
          <rect x="906" y="75" width="44" height="7" rx="3.5" fill="#94A3B8"/>
          <rect x="906" y="92" width="58" height="8" rx="4" fill="#059669"/>
          <rect x="906" y="109" width="48" height="8" rx="4" fill="#10B981"/>
          <rect x="906" y="126" width="36" height="7" rx="3.5" fill="rgba(244,63,94,0.45)"/>
          <rect x="906" y="142" width="52" height="7" rx="3.5" fill="#94A3B8"/>
          <g id="hmCheckBadge" class="hm-check-badge">
            <circle cx="974" cy="144" r="27" fill="#059669" stroke="var(--svg-node-bg)" stroke-width="5"/>
            <path id="hmCheckStroke" class="hm-check-stroke" d="M 962 144 L 971 153 L 987 135" fill="none" stroke="#FFFFFF" stroke-width="4.2" stroke-linecap="round" stroke-linejoin="round"/>
          </g>
          <text x="940" y="210" text-anchor="middle" fill="var(--text-strong)" font-size="21" font-weight="700">Verified Patch</text>
          <rect x="848" y="228" width="184" height="32" rx="16" fill="var(--svg-emerald-bg)" stroke="var(--emerald-border)"/>
          <text x="940" y="248" text-anchor="middle" fill="var(--emerald-ink)" font-size="12" font-weight="700" font-family="monospace">SHA-256 · 0 debris</text>
        </g>
      </svg>
    `;

    const steps = $$(".hm-step", host);
    const trace1 = $("#hmTrace1", host);
    const head1 = $("#hmHead1", host);
    const trace2 = $("#hmTrace2", host);
    const head2 = $("#hmHead2", host);
    const badge = $("#hmCheckBadge", host);
    const checkStroke = $("#hmCheckStroke", host);

    let focusedStep = -1; // -1 = all active
    let traceTimers = [];

    const clearTraceTimers = () => {
      traceTimers.forEach((id) => clearTimeout(id));
      traceTimers = [];
    };

    const setStepFocus = (idx) => {
      focusedStep = idx;
      steps.forEach((g, i) => {
        const isAll = idx === -1;
        g.classList.toggle("active", !isAll && i === idx);
        g.classList.toggle("dimmed", !isAll && i !== idx);
      });
      if (idx === -1) {
        if (captionEl) {
          captionEl.innerHTML =
            "<strong>Host Session → Env + Sandbox → Verified Patch</strong> — Main context stays flat at <code>13.8k</code> median while specialist tools run in isolated worktrees and land only after host SHA-256 verification.";
        }
        if (counterEl) counterEl.textContent = "3 / 3 · VERIFIED";
      } else {
        const info = HERO_STEPS[idx];
        if (captionEl) captionEl.innerHTML = info.caption;
        if (counterEl) counterEl.textContent = info.title;
      }
    };

    const showFinalTrace = () => {
      [trace1, head1, trace2, head2, badge, checkStroke].forEach((el) => el && el.classList.add("drawn"));
      setStepFocus(-1);
    };

    const playVerificationTrace = () => {
      clearTraceTimers();
      if (prefersReducedMotion()) {
        showFinalTrace();
        return;
      }
      [trace1, head1, trace2, head2, badge, checkStroke].forEach((el) => el && el.classList.remove("drawn"));
      setStepFocus(0);

      // Force style flush so CSS dashoffset restarts cleanly
      void host.offsetWidth;

      traceTimers.push(
        setTimeout(() => {
          trace1 && trace1.classList.add("drawn");
          head1 && head1.classList.add("drawn");
          setStepFocus(1);
        }, 140)
      );
      traceTimers.push(
        setTimeout(() => {
          trace2 && trace2.classList.add("drawn");
          head2 && head2.classList.add("drawn");
          setStepFocus(2);
        }, 520)
      );
      traceTimers.push(
        setTimeout(() => {
          badge && badge.classList.add("drawn");
          checkStroke && checkStroke.classList.add("drawn");
        }, 760)
      );
      traceTimers.push(
        setTimeout(() => {
          setStepFocus(-1);
        }, 1220)
      );
    };

    steps.forEach((g, idx) => {
      const activate = () => {
        clearTraceTimers();
        showFinalTrace();
        setStepFocus(focusedStep === idx ? -1 : idx);
      };
      g.addEventListener("click", activate);
      g.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          activate();
        }
      });
    });

    if (replayBtn) replayBtn.addEventListener("click", playVerificationTrace);
    if (stepBtn) {
      stepBtn.addEventListener("click", () => {
        clearTraceTimers();
        showFinalTrace();
        const next = focusedStep >= 2 ? -1 : focusedStep + 1;
        setStepFocus(next);
      });
    }

    // One-shot trigger on first viewport entry
    let hasPlayed = false;
    const obs = new IntersectionObserver(
      (entries) => {
        if (!hasPlayed && entries.some((e) => e.isIntersecting)) {
          hasPlayed = true;
          playVerificationTrace();
          obs.disconnect();
        }
      },
      { threshold: 0.2 }
    );
    obs.observe(host);
  })();

  // ---------- 0c. Interactive Animated 6-Axis Capability Radar Toggle ----------
  (function initInteractiveRadar() {
    const svgHost = $("#radarSvgHost");
    const pillsWrap = $("#radarArmPills");
    const summaryEl = $("#radarArmSummary");
    const upListEl = $("#radarUpstreamList");
    const formulaGrid = $("#radarFormulaGrid");
    const replayBtn = $("#radarReplayBtn");
    const rd = DATA.radarData;
    if (!svgHost || !rd) return;

    const cx = 240;
    const cy = 200;
    const maxR = 136;
    const angles = rd.axes.map((_, i) => -Math.PI / 2 + (i * Math.PI * 2) / rd.axes.length);

    const ptFor = (val, i) => {
      const r = (Math.max(0, Math.min(100, val)) / 100) * maxR;
      return [cx + r * Math.cos(angles[i]), cy + r * Math.sin(angles[i])];
    };
    const pointsStr = (vals) => vals.map((v, i) => ptFor(v, i).map((n) => n.toFixed(1)).join(",")).join(" ");

    // Build static background skeleton once, update polygons/dots dynamically for crisp 60fps morphs
    const ringScales = [33.3, 66.7, 100];
    const ringsMarkup = ringScales
      .map((s, idx) => {
        const pts = angles
          .map((a) => `${(cx + (s / 100) * maxR * Math.cos(a)).toFixed(1)},${(cy + (s / 100) * maxR * Math.sin(a)).toFixed(1)}`)
          .join(" ");
        return `<polygon points="${pts}" fill="none" stroke="${idx === 2 ? "var(--svg-grid-outer)" : "var(--svg-grid)"}" stroke-width="${idx === 2 ? 1.4 : 1.0}"/>`;
      })
      .join("");

    const spokesMarkup = rd.axes
      .map((ax, i) => {
        const [x2, y2] = ptFor(100, i);
        const labelR = maxR + 24;
        const lx = cx + labelR * Math.cos(angles[i]);
        const ly = cy + labelR * Math.sin(angles[i]);
        const anchor = Math.abs(Math.cos(angles[i])) < 0.2 ? "middle" : Math.cos(angles[i]) > 0 ? "start" : "end";
        const yOff = i === 0 ? -8 : i === 3 ? 12 : 2;
        return `
          <line x1="${cx}" y1="${cy}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="var(--svg-grid)" stroke-width="1"/>
          <text x="${lx.toFixed(1)}" y="${(ly + yOff).toFixed(1)}" text-anchor="${anchor}" fill="var(--text-strong)" font-size="11.5" font-weight="700">${ax.label}</text>
          <text id="radarAxisVal-${i}" x="${lx.toFixed(1)}" y="${(ly + yOff + 14).toFixed(1)}" text-anchor="${anchor}" fill="var(--emerald-ink)" font-size="10.5" font-weight="700" font-family="monospace">${rd.arms.agpkg.values[i]}</text>
        `;
      })
      .join("");

    svgHost.innerHTML = `
      <svg viewBox="0 0 480 400" role="img" aria-label="Interactive 6-axis capability radar comparing agpkg, Official, and Direct">
        ${ringsMarkup}
        ${spokesMarkup}
        <polygon id="radarPolyDirect" class="radar-poly" points="${pointsStr(rd.arms.direct.values)}" fill="#f43f5e" fill-opacity="0.09" stroke="#e11d48" stroke-width="2" stroke-linejoin="round"/>
        <polygon id="radarPolyOfficial" class="radar-poly" points="${pointsStr(rd.arms.official.values)}" fill="#f59e0b" fill-opacity="0.11" stroke="#d97706" stroke-width="2.2" stroke-dasharray="6 4" stroke-linejoin="round"/>
        <polygon id="radarPolyAgpkg" class="radar-poly" points="${pointsStr(rd.arms.agpkg.values)}" fill="#10b981" fill-opacity="0.24" stroke="#059669" stroke-width="3" stroke-linejoin="round"/>
        <polygon id="radarFocusMorph" points="${pointsStr(rd.arms.agpkg.values)}" fill="#10b981" fill-opacity="0" stroke="#10b981" stroke-width="0" stroke-linejoin="round" pointer-events="none"/>
        <g id="radarDotsLayer"></g>
      </svg>
    `;

    const polyDirect = $("#radarPolyDirect", svgHost);
    const polyOfficial = $("#radarPolyOfficial", svgHost);
    const polyAgpkg = $("#radarPolyAgpkg", svgHost);
    const polyMorph = $("#radarFocusMorph", svgHost);
    const dotsLayer = $("#radarDotsLayer", svgHost);

    if (formulaGrid) {
      formulaGrid.innerHTML = rd.axes
        .map(
          (ax) => `
        <div class="radar-formula-item">
          <strong style="color:var(--text-strong);">${ax.label}</strong>
          <div style="margin-top:2px;">${ax.formula}</div>
        </div>`
        )
        .join("");
    }

    let currentArm = "all";
    let currentMorphVals = rd.arms.agpkg.values.slice();
    let animFrame = null;

    function renderDots(vals, color) {
      if (!dotsLayer) return;
      dotsLayer.innerHTML = vals
        .map((v, i) => {
          const [x, y] = ptFor(v, i);
          return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="4.6" fill="${color}" stroke="var(--svg-node-bg)" stroke-width="1.6"/>`;
        })
        .join("");
    }

    function updateSideReadout(armKey) {
      if (armKey === "all") {
        if (summaryEl) {
          summaryEl.innerHTML =
            "<strong style='color:var(--emerald-ink);'>Compare All Arms (93 Fair 3-Way Runs)</strong> — Click <code>agpkg</code>, <code>Official</code>, or <code>Direct</code> to morph the radar polygon and inspect exact 6-upstream parity scores.";
        }
        rd.axes.forEach((_, i) => {
          const el = $(`#radarAxisVal-${i}`, svgHost);
          if (el) {
            el.textContent = `${rd.arms.agpkg.values[i]} / ${rd.arms.official.values[i]} / ${rd.arms.direct.values[i]}`;
            el.setAttribute("fill", "var(--emerald-ink)");
          }
        });
      } else {
        const arm = rd.arms[armKey];
        if (summaryEl) {
          summaryEl.innerHTML = `<strong style="color:${arm.stroke};">${arm.label}</strong> — ${arm.summary}`;
        }
        rd.axes.forEach((_, i) => {
          const el = $(`#radarAxisVal-${i}`, svgHost);
          if (el) {
            el.textContent = `${arm.values[i]} / 100`;
            el.setAttribute("fill", arm.stroke);
          }
        });
      }

      if (upListEl) {
        const displayKey = armKey === "all" ? "agpkg" : armKey;
        const armColor = rd.arms[displayKey].stroke;
        upListEl.innerHTML = rd.upstreams
          .map((u) => {
            const m = u[displayKey];
            return `
              <div class="radar-upstream-row">
                <span class="radar-up-name">${u.name}</span>
                <div class="radar-up-bar-track">
                  <div class="radar-up-bar-fill" style="width:${m.norm}%; background:${armColor};"></div>
                </div>
                <div class="radar-up-val mono">
                  <strong style="color:${armColor};">${m.val}</strong>
                  <span class="radar-up-sub">${m.sub}</span>
                </div>
              </div>
            `;
          })
          .join("");
      }
    }

    function animateValues(fromVals, toVals, color, dash, durationMs, onDone) {
      if (animFrame) cancelAnimationFrame(animFrame);
      if (prefersReducedMotion()) {
        currentMorphVals = toVals.slice();
        polyMorph.setAttribute("points", pointsStr(toVals));
        polyMorph.setAttribute("stroke", color);
        polyMorph.setAttribute("fill", color);
        polyMorph.setAttribute("stroke-dasharray", dash || "");
        renderDots(toVals, color);
        if (onDone) onDone();
        return;
      }
      const start = performance.now();
      const step = (now) => {
        const raw = Math.min(1, (now - start) / durationMs);
        const eased = 1 - Math.pow(1 - raw, 3);
        const interp = fromVals.map((fv, i) => fv + (toVals[i] - fv) * eased);
        currentMorphVals = interp;
        polyMorph.setAttribute("points", pointsStr(interp));
        polyMorph.setAttribute("stroke", color);
        polyMorph.setAttribute("fill", color);
        polyMorph.setAttribute("stroke-dasharray", dash || "");
        renderDots(interp, color);
        if (raw < 1) {
          animFrame = requestAnimationFrame(step);
        } else {
          animFrame = null;
          if (onDone) onDone();
        }
      };
      animFrame = requestAnimationFrame(step);
    }

    function setRadarArm(armKey, animateFromOrigin = false) {
      currentArm = armKey;
      if (pillsWrap) {
        $$(".radar-pill", pillsWrap).forEach((p) => p.classList.toggle("active", p.dataset.arm === armKey));
      }
      updateSideReadout(armKey);

      if (armKey === "all") {
        polyAgpkg.setAttribute("fill-opacity", "0.24");
        polyAgpkg.setAttribute("stroke-opacity", "1");
        polyOfficial.setAttribute("fill-opacity", "0.11");
        polyOfficial.setAttribute("stroke-opacity", "0.95");
        polyDirect.setAttribute("fill-opacity", "0.09");
        polyDirect.setAttribute("stroke-opacity", "0.9");
        polyMorph.setAttribute("fill-opacity", "0");
        polyMorph.setAttribute("stroke-width", "0");

        if (animateFromOrigin && !prefersReducedMotion()) {
          if (animFrame) cancelAnimationFrame(animFrame);
          const zeros = [0, 0, 0, 0, 0, 0];
          const start = performance.now();
          const dur = 680;
          const drawAll = (now) => {
            const raw = Math.min(1, (now - start) / dur);
            const eased = 1 - Math.pow(1 - raw, 3);
            const scale = (arr) => arr.map((v) => v * eased);
            polyDirect.setAttribute("points", pointsStr(scale(rd.arms.direct.values)));
            polyOfficial.setAttribute("points", pointsStr(scale(rd.arms.official.values)));
            const agCur = scale(rd.arms.agpkg.values);
            polyAgpkg.setAttribute("points", pointsStr(agCur));
            currentMorphVals = agCur;
            renderDots(agCur, rd.arms.agpkg.stroke);
            if (raw < 1) {
              animFrame = requestAnimationFrame(drawAll);
            } else {
              animFrame = null;
            }
          };
          polyDirect.setAttribute("points", pointsStr(zeros));
          polyOfficial.setAttribute("points", pointsStr(zeros));
          polyAgpkg.setAttribute("points", pointsStr(zeros));
          animFrame = requestAnimationFrame(drawAll);
        } else {
          polyDirect.setAttribute("points", pointsStr(rd.arms.direct.values));
          polyOfficial.setAttribute("points", pointsStr(rd.arms.official.values));
          polyAgpkg.setAttribute("points", pointsStr(rd.arms.agpkg.values));
          currentMorphVals = rd.arms.agpkg.values.slice();
          renderDots(rd.arms.agpkg.values, rd.arms.agpkg.stroke);
        }
        return;
      }

      // Single-arm focus: dim background polygons, morph highlighted polygon cleanly
      const target = rd.arms[armKey];
      polyAgpkg.setAttribute("fill-opacity", "0.03");
      polyAgpkg.setAttribute("stroke-opacity", "0.22");
      polyOfficial.setAttribute("fill-opacity", "0.03");
      polyOfficial.setAttribute("stroke-opacity", "0.22");
      polyDirect.setAttribute("fill-opacity", "0.03");
      polyDirect.setAttribute("stroke-opacity", "0.22");
      polyMorph.setAttribute("fill-opacity", String(target.fillOpacity));
      polyMorph.setAttribute("stroke-width", "3.2");

      const startVals = animateFromOrigin ? [0, 0, 0, 0, 0, 0] : currentMorphVals.slice();
      animateValues(startVals, target.values, target.stroke, target.dash, animateFromOrigin ? 640 : 380);
    }

    if (pillsWrap) {
      $$(".radar-pill", pillsWrap).forEach((btn) => {
        btn.addEventListener("click", () => setRadarArm(btn.dataset.arm || "all", false));
      });
    }
    if (replayBtn) {
      replayBtn.addEventListener("click", () => setRadarArm(currentArm, true));
    }

    // Initial render + one-shot draw-on when scrolled into view
    updateSideReadout("all");
    renderDots(rd.arms.agpkg.values, rd.arms.agpkg.stroke);
    let radarDrawn = false;
    const rObs = new IntersectionObserver(
      (entries) => {
        if (!radarDrawn && entries.some((e) => e.isIntersecting)) {
          radarDrawn = true;
          setRadarArm("all", true);
          rObs.disconnect();
        }
      },
      { threshold: 0.2 }
    );
    rObs.observe(svgHost);
  })();

  // ---------- 1. Interactive Trust-Boundary Systems Blueprint (Hover / Focus Dimming over 180ms) ----------
  const BP_LAYERS = [
    {
      id: "host",
      label: "Host Process",
      counter: "BOUNDARY 1 / 5 · HOST",
      title: "Host Process — Main Agent Session (0 Dotfile Edits · 0 Main MCP Bloat)",
      desc: "Runs your primary coding harness (Claude Code, Codex CLI, DeepSeek Harness, or Antigravity) with a thin <200-word project-local bootloader. Invokes `agpkg prepare --freeze` and never writes to `~/.claude`, `~/.codex`, `~/.dsh`, or `~/.gemini`.",
    },
    {
      id: "store",
      label: "$AGPKG_HOME",
      counter: "BOUNDARY 2 / 5 · STORE",
      title: "$AGPKG_HOME — Isolated Env Store (envs/ · store/ · runs/)",
      desc: "Conda-style isolation root: `store/` holds immutable 40-char Git SHA upstream checkouts (`upstream.lock`), `envs/` holds private `.venv`, CLI shims, and env-scoped `[[mcp]]`, and `runs/<run_id>/` stores ephemeral worktrees, diffs, and `0600` config backups.",
    },
    {
      id: "sandbox",
      label: "OS Sandbox",
      counter: "BOUNDARY 3 / 5 · SANDBOX",
      title: "OS Sandbox — Seatbelt / bwrap / Docker + Sealed Ephemeral Worktree",
      desc: "Executes `git worktree add --detach` followed by `seal_workspace()` (physically stripping `hidden_paths` and sealing `.git` history so `git show` cannot leak removed files). Dispatches RO (`BOOT-ro.md`) and RW (`BOOT-rw.md`) native subagents inside Seatbelt (`6/6` denies) or Linux `bwrap` with verbatim `0600` MCP restore.",
    },
    {
      id: "gate",
      label: "SHA-256 Gate",
      counter: "BOUNDARY 4 / 5 · GATE",
      title: "Host SHA-256 Gate (Outside Sandbox) — Fail-Closed Anti-Tamper Certifier",
      desc: "Runs outside the subagent sandbox in a zero-API-key allowlisted environment. `agpkg verify` re-hashes every frozen file with `os.O_NOFOLLOW`: any 1-byte tamper exits `5` (`FAIL_TAMPERED`, `5/5` adversarial probes blocked) and drops the patch; only `PASS` unlocks `git apply --check --binary`.",
    },
    {
      id: "flow",
      label: "FLOW.md",
      counter: "BOUNDARY 5 / 5 · FLOW",
      title: "FLOW.md State Machine — Multi-Stage Composition, Checkpoints & Rollback",
      desc: "Chains fresh per-stage subagents (`Security → Speed → Shrink`) on one shared ephemeral worktree via `loop`, `hook`, `checkpoint`, and `rollback`. Beats one-shot Direct `3.15×` on realistic 24k-token services (`170.2×` vs `54.1×`) with `0/4` pre-verify host mutations.",
    },
  ];

  (function initSystemsBlueprint() {
    const host = $("#archSvgHost");
    if (!host) return;
    const pillsWrap = $("#bpLayerPills");
    const titleEl = $("#archStepTitle");
    const descEl = $("#archStepDesc");
    const counterEl = $("#archStepCounter");
    const playBtn = $("#archPlayBtn");
    const stepBtn = $("#archStepBtn");
    const resetBtn = $("#archResetBtn");

    host.innerHTML = `
      <svg viewBox="0 0 1140 536" role="img" aria-label="Interactive agpkg Systems Blueprint with 5 inspectable trust boundaries">
        <!-- Connectors (tagged with endpoints so unrelated edges dim smoothly over 180ms) -->
        <g class="bp-connector" data-bp-edges="host,store">
          <line x1="466" y1="68" x2="500" y2="68" stroke="var(--text-muted)" stroke-width="2.2" stroke-linecap="round"/>
          <polygon points="498,63.5 508,68 498,72.5" fill="var(--text-muted)"/>
        </g>
        <g class="bp-connector" data-bp-edges="host,sandbox">
          <line x1="396" y1="118" x2="396" y2="152" stroke="var(--emerald)" stroke-width="2.4" stroke-linecap="round"/>
          <polygon points="391.5,150 396,160 400.5,150" fill="var(--emerald)"/>
        </g>
        <g class="bp-connector" data-bp-edges="store,sandbox">
          <line x1="628" y1="118" x2="628" y2="152" stroke="var(--text-muted)" stroke-width="2.2" stroke-linecap="round"/>
          <polygon points="623.5,150 628,160 632.5,150" fill="var(--text-muted)"/>
        </g>
        <g class="bp-connector" data-bp-edges="sandbox,gate">
          <line x1="774" y1="336" x2="808" y2="336" stroke="var(--emerald)" stroke-width="2.8" stroke-linecap="round"/>
          <polygon points="806,331.5 816,336 806,340.5" fill="var(--emerald)"/>
        </g>
        <g class="bp-connector" data-bp-edges="gate,flow">
          <polyline points="898,382 898,414 786,414 786,438" fill="none" stroke="var(--emerald)" stroke-width="2.2"/>
          <polygon points="781.5,436 786,445 790.5,436" fill="var(--emerald)"/>
          <polyline points="1038,382 1038,414 1004,414 1004,438" fill="none" stroke="var(--rose)" stroke-width="2" stroke-dasharray="4 3"/>
          <polygon points="999.5,436 1004,445 1008.5,436" fill="var(--rose)"/>
        </g>
        <g class="bp-connector" data-bp-edges="flow,sandbox">
          <line x1="344" y1="444" x2="344" y2="404" stroke="var(--emerald)" stroke-width="2.2" stroke-dasharray="5 3"/>
          <polygon points="339.5,406 344,396 348.5,406" fill="var(--emerald)"/>
        </g>

        <!-- Layer 1: Host Process -->
        <g class="bp-layer" data-bp-node="host" tabindex="0" role="button" aria-label="Host Process boundary">
          <rect class="bp-outer" x="18" y="18" width="448" height="100" rx="14" fill="var(--svg-node-bg)" stroke="var(--svg-node-stroke)" stroke-width="1.8"/>
          <text x="36" y="41" fill="var(--text-muted)" font-size="10.5" font-weight="800" font-family="monospace" letter-spacing="0.06em">HOST PROCESS · MAIN AGENT SESSION</text>
          <text x="36" y="67" fill="var(--text-strong)" font-size="15" font-weight="700">Claude · Codex · dsh · Antigravity</text>
          <rect x="36" y="80" width="208" height="24" rx="6" fill="var(--svg-inner-bg)" stroke="var(--svg-node-stroke)"/>
          <text x="46" y="96" fill="var(--text)" font-size="11" font-family="monospace">agpkg prepare --freeze</text>
          <rect x="256" y="80" width="192" height="24" rx="6" fill="var(--svg-emerald-bg)" stroke="var(--emerald-border)"/>
          <text x="352" y="96" text-anchor="middle" fill="var(--emerald-ink)" font-size="11" font-weight="700" font-family="monospace">0 dotfile · 0 MCP bloat</text>
        </g>

        <!-- Layer 2: $AGPKG_HOME -->
        <g class="bp-layer" data-bp-node="store" tabindex="0" role="button" aria-label="AGPKG_HOME store boundary">
          <rect class="bp-outer" x="508" y="18" width="614" height="100" rx="14" fill="var(--svg-node-bg)" stroke="var(--svg-node-stroke)" stroke-width="1.8"/>
          <text x="526" y="41" fill="var(--text-muted)" font-size="10.5" font-weight="800" font-family="monospace" letter-spacing="0.06em">$AGPKG_HOME · ISOLATED ENV STORE</text>
          <rect x="526" y="54" width="182" height="50" rx="9" fill="var(--svg-inner-bg)" stroke="var(--svg-node-stroke)"/>
          <text x="538" y="74" fill="var(--text-strong)" font-size="12.5" font-weight="700" font-family="monospace">envs/</text>
          <text x="538" y="92" fill="var(--text-muted)" font-size="10.5" font-family="monospace">.venv + [[mcp]]</text>
          <rect x="724" y="54" width="190" height="50" rx="9" fill="var(--svg-inner-bg)" stroke="var(--svg-node-stroke)"/>
          <text x="736" y="74" fill="var(--text-strong)" font-size="12.5" font-weight="700" font-family="monospace">store/</text>
          <text x="736" y="92" fill="var(--text-muted)" font-size="10.5" font-family="monospace">upstream.lock (SHA)</text>
          <rect x="930" y="54" width="174" height="50" rx="9" fill="var(--svg-inner-bg)" stroke="var(--svg-node-stroke)"/>
          <text x="942" y="74" fill="var(--text-strong)" font-size="12.5" font-weight="700" font-family="monospace">runs/</text>
          <text x="942" y="92" fill="var(--text-muted)" font-size="10.5" font-family="monospace">worktrees + diffs</text>
        </g>

        <!-- Layer 3: OS Sandbox -->
        <g class="bp-layer" data-bp-node="sandbox" tabindex="0" role="button" aria-label="OS Sandbox boundary">
          <rect class="bp-outer" x="18" y="160" width="756" height="236" rx="16" fill="var(--svg-amber-bg)" stroke="var(--amber)" stroke-width="2" stroke-dasharray="7 5"/>
          <rect x="36" y="148" width="320" height="24" rx="12" fill="var(--amber)"/>
          <text x="196" y="164" text-anchor="middle" fill="#FFFFFF" font-size="10" font-weight="800" font-family="monospace" letter-spacing="0.06em">OS SANDBOX · SEATBELT / BWRAP / DOCKER</text>

          <rect x="40" y="186" width="324" height="68" rx="12" fill="var(--svg-node-bg)" stroke="var(--amber-border)" stroke-width="1.4"/>
          <text x="56" y="210" fill="var(--text-strong)" font-size="12.5" font-weight="700" font-family="monospace">git worktree add --detach</text>
          <text x="56" y="230" fill="var(--text-muted)" font-size="11" font-family="monospace">ephemeral copy · host repo untouched</text>

          <line x1="364" y1="220" x2="402" y2="220" stroke="var(--amber)" stroke-width="2" stroke-linecap="round"/>
          <polygon points="400,215.5 409,220 400,224.5" fill="var(--amber)"/>

          <rect x="409" y="186" width="343" height="68" rx="12" fill="var(--svg-node-bg)" stroke="var(--amber-border)" stroke-width="1.4"/>
          <text x="425" y="210" fill="var(--text-strong)" font-size="12.5" font-weight="700" font-family="monospace">seal_workspace()</text>
          <text x="425" y="230" fill="var(--text-muted)" font-size="11" font-family="monospace">strip hidden_paths · seal .git history</text>
          <rect x="674" y="195" width="66" height="20" rx="6" fill="var(--svg-amber-bg)" stroke="var(--amber-border)"/>
          <text x="707" y="209" text-anchor="middle" fill="var(--amber-ink)" font-size="9.5" font-weight="800" font-family="monospace">6/6 DENY</text>

          <line x1="202" y1="254" x2="202" y2="278" stroke="var(--amber)" stroke-width="2"/>
          <polygon points="197.5,276 202,285 206.5,276" fill="var(--amber)"/>
          <line x1="580" y1="254" x2="580" y2="278" stroke="var(--amber)" stroke-width="2"/>
          <polygon points="575.5,276 580,285 584.5,276" fill="var(--amber)"/>

          <rect x="40" y="286" width="324" height="90" rx="12" fill="var(--svg-node-bg)" stroke="var(--emerald-border)" stroke-width="1.5"/>
          <rect x="56" y="300" width="40" height="22" rx="6" fill="var(--svg-inner-bg)" stroke="var(--svg-node-stroke)"/>
          <text x="76" y="315" text-anchor="middle" fill="var(--text-strong)" font-size="11" font-weight="700" font-family="monospace">RO</text>
          <text x="106" y="316" fill="var(--text-strong)" font-size="14" font-weight="700">Audit / Localize Subagent</text>
          <text x="56" y="339" fill="var(--emerald-ink)" font-size="11" font-family="monospace">BOOT-ro.md · ro-snapshot</text>
          <text x="56" y="359" fill="var(--text-muted)" font-size="11" font-family="monospace">read-only plan · 0 write perms</text>

          <line x1="364" y1="331" x2="402" y2="331" stroke="var(--emerald)" stroke-width="2.2" stroke-linecap="round"/>
          <polygon points="400,326.5 409,331 400,335.5" fill="var(--emerald)"/>

          <rect x="409" y="286" width="343" height="90" rx="12" fill="var(--svg-node-bg)" stroke="var(--emerald)" stroke-width="1.8"/>
          <rect x="425" y="300" width="40" height="22" rx="6" fill="var(--svg-emerald-bg)" stroke="var(--emerald-border)"/>
          <text x="445" y="315" text-anchor="middle" fill="var(--emerald-ink)" font-size="11" font-weight="700" font-family="monospace">RW</text>
          <text x="475" y="316" fill="var(--text-strong)" font-size="14" font-weight="700">Fix / Optimize Subagent</text>
          <text x="425" y="339" fill="var(--emerald-ink)" font-size="11" font-family="monospace">BOOT-rw.md · 0600 MCP restore</text>
          <text x="425" y="359" fill="var(--text-muted)" font-size="11" font-family="monospace">scoped tools · edits src/ only</text>
        </g>

        <!-- Layer 4: Host SHA-256 Gate -->
        <g class="bp-layer" data-bp-node="gate" tabindex="0" role="button" aria-label="Host SHA-256 Gate boundary">
          <rect class="bp-outer" x="816" y="160" width="306" height="236" rx="16" fill="var(--svg-emerald-bg)" stroke="var(--emerald)" stroke-width="2.2"/>
          <rect x="834" y="148" width="212" height="24" rx="12" fill="#059669"/>
          <text x="940" y="164" text-anchor="middle" fill="#FFFFFF" font-size="10" font-weight="800" font-family="monospace" letter-spacing="0.06em">HOST SHA-256 GATE (OUTSIDE)</text>

          <rect x="836" y="186" width="266" height="90" rx="12" fill="var(--svg-node-bg)" stroke="var(--emerald-border)" stroke-width="1.5"/>
          <text x="852" y="211" fill="var(--emerald-ink)" font-size="13.5" font-weight="700" font-family="monospace">agpkg verify</text>
          <text x="852" y="233" fill="var(--text)" font-size="11" font-family="monospace">O_NOFOLLOW · SHA-256 freeze</text>
          <text x="852" y="253" fill="var(--text-muted)" font-size="11" font-family="monospace">tests/ &amp; bench/ · 5/5 blocked</text>

          <line x1="898" y1="276" x2="898" y2="302" stroke="var(--emerald)" stroke-width="2"/>
          <polygon points="893.5,300 898,309 902.5,300" fill="var(--emerald)"/>
          <line x1="1038" y1="276" x2="1038" y2="302" stroke="var(--rose)" stroke-width="2"/>
          <polygon points="1033.5,300 1038,309 1042.5,300" fill="var(--rose)"/>

          <rect x="836" y="310" width="126" height="70" rx="12" fill="#059669"/>
          <text x="899" y="338" text-anchor="middle" fill="#FFFFFF" font-size="13.5" font-weight="800" font-family="monospace">PASS</text>
          <text x="899" y="359" text-anchor="middle" fill="#ECFDF5" font-size="10.5" font-family="monospace">git apply</text>

          <rect x="974" y="310" width="128" height="70" rx="12" fill="var(--svg-rose-bg)" stroke="var(--rose)" stroke-width="1.6"/>
          <text x="1038" y="338" text-anchor="middle" fill="var(--rose-ink)" font-size="12" font-weight="800" font-family="monospace">TAMPERED</text>
          <text x="1038" y="359" text-anchor="middle" fill="var(--rose-ink)" font-size="10.5" font-family="monospace">exit 5 · drop</text>
        </g>

        <!-- Layer 5: FLOW.md State Machine -->
        <g class="bp-layer" data-bp-node="flow" tabindex="0" role="button" aria-label="FLOW.md state machine boundary">
          <rect class="bp-outer" x="18" y="432" width="1104" height="86" rx="16" fill="var(--svg-node-bg)" stroke="var(--svg-node-stroke)" stroke-width="1.8"/>
          <text x="38" y="460" fill="var(--emerald-ink)" font-size="10.5" font-weight="800" font-family="monospace" letter-spacing="0.06em">FLOW.MD STATE MACHINE</text>
          <text x="38" y="482" fill="var(--text-muted)" font-size="11" font-family="monospace">multi-stage composition</text>
          <text x="38" y="500" fill="var(--text-muted)" font-size="11" font-family="monospace">fresh subagent per stage</text>

          <rect x="244" y="446" width="204" height="58" rx="11" fill="var(--svg-inner-bg)" stroke="var(--svg-node-stroke)"/>
          <text x="258" y="470" fill="var(--text-strong)" font-size="12.5" font-weight="700" font-family="monospace">loop: stage</text>
          <text x="258" y="489" fill="var(--text-muted)" font-size="10.5" font-family="monospace">Security → Speed → Shrink</text>

          <line x1="450" y1="475" x2="476" y2="475" stroke="var(--emerald)" stroke-width="2"/>
          <polygon points="474,470.5 483,475 474,479.5" fill="var(--emerald)"/>

          <rect x="485" y="446" width="174" height="58" rx="11" fill="var(--svg-inner-bg)" stroke="var(--svg-node-stroke)"/>
          <text x="499" y="470" fill="var(--text-strong)" font-size="12.5" font-weight="700" font-family="monospace">hook:</text>
          <text x="499" y="489" fill="var(--text-muted)" font-size="10.5" font-family="monospace">verify + bench gate</text>

          <line x1="661" y1="475" x2="687" y2="475" stroke="var(--emerald)" stroke-width="2"/>
          <polygon points="685,470.5 694,475 685,479.5" fill="var(--emerald)"/>

          <rect x="696" y="446" width="178" height="58" rx="11" fill="var(--svg-emerald-bg)" stroke="var(--emerald-border)"/>
          <text x="710" y="470" fill="var(--emerald-ink)" font-size="12.5" font-weight="700" font-family="monospace">checkpoint</text>
          <text x="710" y="489" fill="var(--text-muted)" font-size="10.5" font-family="monospace">commit verified delta</text>

          <line x1="912" y1="475" x2="884" y2="475" stroke="var(--rose)" stroke-width="1.9"/>
          <polygon points="886,470.5 877,475 886,479.5" fill="var(--rose)"/>

          <rect x="914" y="446" width="186" height="58" rx="11" fill="var(--svg-rose-bg)" stroke="var(--rose-border)"/>
          <text x="928" y="470" fill="var(--rose-ink)" font-size="12.5" font-weight="700" font-family="monospace">rollback</text>
          <text x="928" y="489" fill="var(--text-muted)" font-size="10.5" font-family="monospace">restore prev ckpt</text>
        </g>
      </svg>
    `;

    const layerNodes = $$("[data-bp-node]", host);
    const connectors = $$("[data-bp-edges]", host);
    const pills = pillsWrap ? $$("[data-bp-layer]", pillsWrap) : [];

    let lockedLayer = "all";
    let walkTimer = null;
    let walkIdx = 0;

    function applyHighlight(layerId) {
      const isAll = !layerId || layerId === "all";
      layerNodes.forEach((g) => {
        const id = g.getAttribute("data-bp-node");
        g.classList.toggle("bp-dimmed", !isAll && id !== layerId);
        g.classList.toggle("bp-focused", !isAll && id === layerId);
      });
      connectors.forEach((c) => {
        const edges = (c.getAttribute("data-bp-edges") || "").split(",");
        c.classList.toggle("bp-dimmed", !isAll && !edges.includes(layerId));
      });
      pills.forEach((p) => {
        p.classList.toggle("active", p.getAttribute("data-bp-layer") === (isAll ? "all" : layerId));
      });

      if (isAll) {
        if (titleEl) titleEl.textContent = "Systems Blueprint — All 5 Trust Boundaries Active";
        if (descEl) {
          descEl.textContent =
            "Hover, focus, or click Host Process, $AGPKG_HOME, OS Sandbox, SHA-256 Gate, or FLOW.md to dim unrelated paths over 180ms and inspect the active isolation contract.";
        }
        if (counterEl) counterEl.textContent = "5 BOUNDARIES";
      } else {
        const info = BP_LAYERS.find((l) => l.id === layerId);
        if (info) {
          if (titleEl) titleEl.textContent = info.title;
          if (descEl) descEl.textContent = info.desc;
          if (counterEl) counterEl.textContent = info.counter;
        }
      }
    }

    function stopWalk() {
      if (walkTimer) {
        clearInterval(walkTimer);
        walkTimer = null;
        if (playBtn) playBtn.textContent = "▶ Walk Layers";
      }
    }

    layerNodes.forEach((g) => {
      const id = g.getAttribute("data-bp-node");
      g.addEventListener("pointerenter", () => {
        if (!walkTimer) applyHighlight(id);
      });
      g.addEventListener("pointerleave", () => {
        if (!walkTimer) applyHighlight(lockedLayer);
      });
      g.addEventListener("focus", () => {
        if (!walkTimer) applyHighlight(id);
      });
      g.addEventListener("blur", () => {
        if (!walkTimer) applyHighlight(lockedLayer);
      });
      g.addEventListener("click", () => {
        stopWalk();
        lockedLayer = lockedLayer === id ? "all" : id;
        applyHighlight(lockedLayer);
      });
      g.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          stopWalk();
          lockedLayer = lockedLayer === id ? "all" : id;
          applyHighlight(lockedLayer);
        }
      });
    });

    pills.forEach((btn) => {
      const id = btn.getAttribute("data-bp-layer") || "all";
      btn.addEventListener("click", () => {
        stopWalk();
        lockedLayer = id;
        applyHighlight(lockedLayer);
      });
      btn.addEventListener("pointerenter", () => {
        if (!walkTimer && id !== "all") applyHighlight(id);
      });
      btn.addEventListener("pointerleave", () => {
        if (!walkTimer) applyHighlight(lockedLayer);
      });
    });

    if (playBtn) {
      playBtn.addEventListener("click", () => {
        if (walkTimer) {
          stopWalk();
          return;
        }
        walkIdx = 0;
        lockedLayer = BP_LAYERS[0].id;
        applyHighlight(lockedLayer);
        playBtn.textContent = "⏸ Pause";
        walkTimer = setInterval(() => {
          walkIdx += 1;
          if (walkIdx >= BP_LAYERS.length) {
            stopWalk();
            lockedLayer = "all";
            applyHighlight("all");
            return;
          }
          lockedLayer = BP_LAYERS[walkIdx].id;
          applyHighlight(lockedLayer);
        }, 1700);
      });
    }

    if (stepBtn) {
      stepBtn.addEventListener("click", () => {
        stopWalk();
        const curIdx = BP_LAYERS.findIndex((l) => l.id === lockedLayer);
        const nextIdx = curIdx + 1;
        lockedLayer = nextIdx >= BP_LAYERS.length ? "all" : BP_LAYERS[nextIdx].id;
        applyHighlight(lockedLayer);
      });
    }

    if (resetBtn) {
      resetBtn.addEventListener("click", () => {
        stopWalk();
        lockedLayer = "all";
        applyHighlight("all");
      });
    }

    applyHighlight("all");
  })();

  // ---------- 1b. Enhanced FLOW.md Sequential Stage Visualizer (Security -> ckpt -> Speed -> ckpt -> Shrink -> SHA-256) ----------
  const FLOW_PILLS = [
    { id: "sec", label: "01 Security", isCkpt: false },
    { id: "ckpt1", label: "ckpt-1", isCkpt: true },
    { id: "speed", label: "02 Speed", isCkpt: false },
    { id: "ckpt2", label: "ckpt-2", isCkpt: true },
    { id: "shrink", label: "03 Shrink", isCkpt: false },
    { id: "sha", label: "SHA-256 Gate", isCkpt: false },
  ];

  const FLOW_SIM_NODES = [
    { id: "sec", x: 24, y: 34, w: 146, h: 74, tag: "STAGE 01 · RO→RW", title: "Security Fix", sub: "2 CVEs · frozen tests", color: "#3b82f6" },
    { id: "ckpt1", x: 192, y: 34, w: 112, h: 74, tag: "GATE · CKPT", title: "ckpt-1", sub: "git commit", color: "#10b981" },
    { id: "speed", x: 326, y: 34, w: 156, h: 74, tag: "STAGE 02 · RBA", title: "Speed Optimize", sub: "170.2× med (3.15×)", color: "#8b5cf6" },
    { id: "ckpt2", x: 504, y: 34, w: 112, h: 74, tag: "GATE · CKPT", title: "ckpt-2", sub: "bench PASS", color: "#10b981" },
    { id: "shrink", x: 638, y: 34, w: 152, h: 74, tag: "STAGE 03 · NANO", title: "Shrink Code", sub: "-83.6% · 18.7k ctx", color: "#06b6d4" },
    { id: "sha", x: 812, y: 34, w: 152, h: 74, tag: "HOST GATE", title: "SHA-256 Verify", sub: "PASS → git apply", color: "#059669" },
    { id: "hook", x: 266, y: 170, w: 224, h: 72, tag: "TOOL · HOOK", title: "diff_lines >= 120", sub: "after_loop_iter → review", color: "#f59e0b" },
    { id: "rollback", x: 530, y: 170, w: 224, h: 72, tag: "FAIL-CLOSED", title: "gate::rollback", sub: "exit 5 → restore ckpt-2", color: "#f43f5e" },
  ];

  const FLOW_SIM_SCENES = [
    {
      pulseIdx: 0,
      activeId: "sec",
      hookLit: false,
      rollback: false,
      diff: "2 CVEs patched · 0 host mut",
      status: "STAGE 1 · SECURITY",
      ckpts: [{ id: "ckpt-0 (base)", state: "active" }],
      title: "Stage 1 · Security Fix (Fresh Subagent on Shared Worktree)",
      desc: "Patches SQLi / path traversal / command injection inside an ephemeral git-worktree while `tests/test_security.py` and `bench/bench.py` remain SHA-256 frozen. Target host repo stays completely untouched.",
    },
    {
      pulseIdx: 1,
      activeId: "ckpt1",
      hookLit: false,
      rollback: false,
      diff: "sec PASS · ckpt-1 committed",
      status: "CHECKPOINT 1 SAVED",
      ckpts: [
        { id: "ckpt-0", state: "active" },
        { id: "ckpt-1 (sec-pass)", state: "active" },
      ],
      title: "Checkpoint 1 · Deterministic Host Gate Commits Verified Security Delta",
      desc: "Zero LLM involvement: host verifies security tests and SHA-256 manifest, then commits `ckpt-1` inside the ephemeral worktree before spawning a clean optimization subagent.",
    },
    {
      pulseIdx: 2,
      activeId: "speed",
      hookLit: false,
      rollback: false,
      diff: "speedup: 170.2× (3.15× vs Direct)",
      status: "STAGE 2 · SPEED",
      ckpts: [
        { id: "ckpt-0", state: "active" },
        { id: "ckpt-1", state: "active" },
        { id: "speed-candidate", state: "active" },
      ],
      title: "Stage 2 · ResearchBoost Performance Optimization (Clean Context)",
      desc: "Starts with a fresh context window (`18.7k` median peak vs `32.5k` Direct), optimizing hot paths on top of `ckpt-1` to hit `170.2×` median speedup across 4 realistic 24k-token services.",
    },
    {
      pulseIdx: 3,
      activeId: "ckpt2",
      hookLit: false,
      rollback: false,
      diff: "170.2× verified · ckpt-2 saved",
      status: "CHECKPOINT 2 SAVED",
      ckpts: [
        { id: "ckpt-0", state: "active" },
        { id: "ckpt-1", state: "active" },
        { id: "ckpt-2 (speed-pass)", state: "active" },
      ],
      title: "Checkpoint 2 · Speed + Security Verified & Locked Before Shrinking",
      desc: "Locks the `170.2×` fast implementation into `ckpt-2`. If the subsequent shrinking stage regresses latency or tampers with tests, `gate::rollback` restores `ckpt-2` atomically.",
    },
    {
      pulseIdx: 4,
      activeId: "shrink",
      hookLit: false,
      rollback: false,
      diff: "170.2× · -83.6% shrink · 18.7k ctx",
      status: "STAGE 3 · SHRINK",
      ckpts: [
        { id: "ckpt-0", state: "active" },
        { id: "ckpt-1", state: "active" },
        { id: "ckpt-2", state: "active" },
        { id: "ckpt-3 (shrink)", state: "active" },
      ],
      title: "Stage 3 · Nanolize Code Compression (Env-Scoped MCP, 0 Main Bloat)",
      desc: "Simplifies dead abstractions (`-83.6%` median token reduction) using its private env-scoped MCP inside the shared worktree while preserving both security fixes and `170.2×` speed.",
    },
    {
      pulseIdx: 5,
      activeId: "sha",
      hookLit: false,
      rollback: false,
      diff: "PASS · 0 tamper · 0/4 host mut",
      status: "SHA-256 PASS → APPLY",
      ckpts: [
        { id: "ckpt-0..3", state: "active" },
        { id: "SHA-256 PASS", state: "active" },
        { id: "git apply --check", state: "active" },
      ],
      title: "Host SHA-256 Gate · PASS → Fail-Closed Landing (`agpkg apply`)",
      desc: "Re-hashes every frozen test & benchmark file via `os.O_NOFOLLOW`, passes full suite in a zero-API-key allowlisted env, and unlocks `git apply --check --binary` with `0` debris.",
    },
    {
      pulseIdx: 2,
      activeId: "hook",
      hookLit: true,
      rollback: false,
      diff: "diff_lines: +142 >= 120 (HOOK)",
      status: "HOOK FIRED",
      ckpts: [
        { id: "ckpt-0", state: "active" },
        { id: "ckpt-1", state: "active" },
        { id: "hook: deep-code-review", state: "active" },
      ],
      title: "[tool] Hook Fired (`diff_lines >= 120`) — Automatic Review Pass",
      desc: "Host inspects real `git diff --numstat`; crossing 120 changed lines automatically triggers a read-only audit subagent on the same shared worktree before promoting to `ckpt-2`.",
    },
    {
      pulseIdx: 5,
      activeId: "rollback",
      hookLit: false,
      rollback: true,
      diff: "EXIT 5 · ROLLED BACK → ckpt-2",
      status: "FAIL_TAMPERED → ROLLBACK",
      ckpts: [
        { id: "ckpt-0", state: "active" },
        { id: "ckpt-1", state: "active" },
        { id: "ckpt-2 (restored)", state: "active" },
        { id: "tampered-edit (reverted)", state: "rolled" },
      ],
      title: "Tamper Simulation · 1-Byte Test Edit Caught → Exit 5 & Automatic Rollback",
      desc: "Host SHA-256 Gate detects a 1-byte modification inside frozen `tests/` (`O_NOFOLLOW`), returns `FAIL_TAMPERED` (exit `5`), rolls the worktree back to `ckpt-2`, and permanently blocks `agpkg apply`.",
    },
  ];

  (function initFlowVisualizer() {
    const host = $("#flowSimSvgHost");
    const strip = $("#flowPulseStrip");
    if (!host) return;

    let flowIdx = 0;
    let flowTimer = null;

    function stopFlowPlay() {
      if (flowTimer) {
        clearInterval(flowTimer);
        flowTimer = null;
        const btn = $("#flowSimPlayBtn");
        if (btn) btn.textContent = "▶ Play Stage Pulse";
      }
    }

    function renderFlowSim() {
      const sc = FLOW_SIM_SCENES[flowIdx];

      // 1. Render Sequential Stage Pulse Pill Strip
      if (strip) {
        strip.innerHTML = FLOW_PILLS.map((pill, i) => {
          const isTamperedNode = sc.rollback && i === FLOW_PILLS.length - 1;
          const isActive = !sc.rollback && i === sc.pulseIdx;
          const isDone = i < sc.pulseIdx || (sc.rollback && i <= 3);
          const cls = [
            "fp-stage",
            "mono",
            pill.isCkpt ? "ckpt" : "",
            isTamperedNode ? "tampered" : isActive ? "active" : isDone ? "done" : "",
          ]
            .filter(Boolean)
            .join(" ");

          let conn = "";
          if (i < FLOW_PILLS.length - 1) {
            const connTampered = sc.rollback && i >= 3;
            const connLit = !sc.rollback && i < sc.pulseIdx;
            conn = `<span class="fp-conn ${connTampered ? "tampered" : connLit ? "lit" : ""}" aria-hidden="true"></span>`;
          }
          return `<button type="button" class="${cls}" data-fp-idx="${i}">${pill.label}</button>${conn}`;
        }).join("");

        $$("[data-fp-idx]", strip).forEach((btn) => {
          btn.addEventListener("click", () => {
            stopFlowPlay();
            flowIdx = Number(btn.dataset.fpIdx);
            renderFlowSim();
          });
        });
      }

      // 2. Render Shared-Worktree SVG Diagram
      const topIds = ["sec", "ckpt1", "speed", "ckpt2", "shrink", "sha"];
      const nodeById = Object.fromEntries(FLOW_SIM_NODES.map((n) => [n.id, n]));

      let wires = "";
      for (let i = 0; i < topIds.length - 1; i++) {
        const a = nodeById[topIds[i]];
        const b = nodeById[topIds[i + 1]];
        const x1 = a.x + a.w;
        const y1 = a.y + a.h / 2;
        const x2 = b.x;
        const y2 = b.y + b.h / 2;
        const isLit = !sc.rollback && i < sc.pulseIdx;
        const isTamperedEdge = sc.rollback && i >= 3;
        const stroke = isTamperedEdge ? "#f43f5e" : isLit ? "#10b981" : "var(--svg-grid-outer)";
        wires += `<line x1="${x1}" y1="${y1}" x2="${x2 - 6}" y2="${y2}" stroke="${stroke}" stroke-width="${isLit || isTamperedEdge ? 2.8 : 2}" stroke-linecap="round"/>`;
        wires += `<polygon points="${x2 - 7},${y2 - 4.5} ${x2},${y2} ${x2 - 7},${y2 + 4.5}" fill="${stroke}"/>`;
      }

      const speedN = nodeById.speed;
      const hookN = nodeById.hook;
      const shaN = nodeById.sha;
      const ckpt2N = nodeById.ckpt2;
      const rbN = nodeById.rollback;

      const hookStroke = sc.hookLit ? "#f59e0b" : "var(--svg-grid-outer)";
      const rbStroke = sc.rollback ? "#f43f5e" : "var(--svg-grid-outer)";

      wires += `
        <path d="M ${speedN.x + speedN.w / 2} ${speedN.y + speedN.h} L ${speedN.x + speedN.w / 2} 140 L ${hookN.x + hookN.w / 2} 140 L ${hookN.x + hookN.w / 2} ${hookN.y}"
          fill="none" stroke="${hookStroke}" stroke-width="${sc.hookLit ? 2.6 : 1.6}" stroke-dasharray="${sc.hookLit ? "" : "5 4"}"/>
        <path d="M ${shaN.x + shaN.w / 2} ${shaN.y + shaN.h} L ${shaN.x + shaN.w / 2} 206 L ${rbN.x + rbN.w} 206"
          fill="none" stroke="${rbStroke}" stroke-width="${sc.rollback ? 2.8 : 1.6}" stroke-dasharray="${sc.rollback ? "" : "5 4"}"/>
        <path d="M ${rbN.x} 206 L ${ckpt2N.x + ckpt2N.w / 2} 206 L ${ckpt2N.x + ckpt2N.w / 2} ${ckpt2N.y + ckpt2N.h + 2}"
          fill="none" stroke="${rbStroke}" stroke-width="${sc.rollback ? 2.8 : 1.6}" stroke-dasharray="${sc.rollback ? "" : "5 4"}"/>
        <polygon points="${ckpt2N.x + ckpt2N.w / 2 - 4.5},${ckpt2N.y + ckpt2N.h + 8} ${ckpt2N.x + ckpt2N.w / 2},${ckpt2N.y + ckpt2N.h} ${ckpt2N.x + ckpt2N.w / 2 + 4.5},${ckpt2N.y + ckpt2N.h + 8}" fill="${rbStroke}"/>
      `;

      const nodesMarkup = FLOW_SIM_NODES.map((n) => {
        const isAct = n.id === sc.activeId || (sc.rollback && n.id === "sha");
        const isTop = topIds.includes(n.id);
        const topIdx = topIds.indexOf(n.id);
        const isPassed = isTop && !sc.rollback && topIdx < sc.pulseIdx;
        const accent = sc.rollback && (n.id === "sha" || n.id === "rollback") ? "#f43f5e" : n.color;
        const opacity = isAct ? 1 : isPassed ? 0.92 : sc.rollback && n.id === "ckpt2" ? 0.96 : 0.56;
        const fill = isAct ? `${accent}24` : "var(--svg-node-bg)";
        const stroke = isAct ? accent : isPassed ? "var(--emerald-border)" : "var(--svg-node-stroke)";
        return `
          <g class="node-card ${isAct ? "active" : ""}" data-flow-node="${n.id}" style="opacity:${opacity}; transition:opacity 240ms ease;">
            <rect class="node-rect" x="${n.x}" y="${n.y}" width="${n.w}" height="${n.h}" fill="${fill}" stroke="${stroke}"/>
            <rect x="${n.x}" y="${n.y}" width="${n.w}" height="4" rx="2" fill="${accent}" opacity="${isAct ? 1 : 0.5}"/>
            <text x="${n.x + 10}" y="${n.y + 21}" fill="${accent}" font-size="9.5" font-weight="800" font-family="monospace">${n.tag}</text>
            <text x="${n.x + 10}" y="${n.y + 42}" fill="var(--text-strong)" font-size="12.5" font-weight="700">${n.title}</text>
            <text x="${n.x + 10}" y="${n.y + 60}" fill="var(--text-muted)" font-size="10.2" font-family="monospace">${n.sub}</text>
          </g>
        `;
      }).join("");

      host.innerHTML = `<svg viewBox="0 0 988 260" role="img" aria-label="FLOW.md shared worktree stage visualizer">${wires}${nodesMarkup}</svg>`;

      $("#flowSimTitle").textContent = sc.title;
      $("#flowSimDesc").textContent = sc.desc;
      $("#flowSimCounter").textContent =
        sc.rollback ? "ROLLBACK · EXIT 5" : sc.hookLit ? "HOOK FIRED" : `${sc.pulseIdx + 1} / 6`;
      $("#flowSimDiffPill").textContent = sc.diff;
      const stPill = $("#flowSimStatusPill");
      stPill.textContent = sc.status;
      stPill.className = sc.rollback ? "pill-no mono" : sc.hookLit ? "pill-amber mono" : "pill-yes mono";
      $("#flowSimCkpts").innerHTML =
        `<span class="mono" style="color:var(--text-muted);font-weight:700;">Checkpoints:</span>` +
        sc.ckpts.map((c) => `<span class="ckpt-pill ${c.state} mono">${c.id}</span>`).join("");

      const nodeMap = { sec: 0, ckpt1: 1, speed: 2, ckpt2: 3, shrink: 4, sha: 5, hook: 6, rollback: 7 };
      $$("[data-flow-node]", host).forEach((el) => {
        el.addEventListener("click", () => {
          stopFlowPlay();
          flowIdx = nodeMap[el.dataset.flowNode] ?? 0;
          renderFlowSim();
        });
      });
    }

    $("#flowSimPlayBtn").addEventListener("click", () => {
      if (flowTimer) {
        stopFlowPlay();
        return;
      }
      flowIdx = 0;
      renderFlowSim();
      $("#flowSimPlayBtn").textContent = "⏸ Pause";
      flowTimer = setInterval(() => {
        if (flowIdx >= 5) {
          stopFlowPlay();
          return;
        }
        flowIdx += 1;
        renderFlowSim();
      }, 950);
    });

    $("#flowSimNextBtn").addEventListener("click", () => {
      stopFlowPlay();
      flowIdx = flowIdx >= 5 ? 0 : flowIdx + 1;
      renderFlowSim();
    });
    $("#flowSimHookBtn").addEventListener("click", () => {
      stopFlowPlay();
      flowIdx = 6;
      renderFlowSim();
    });
    $("#flowSimRollbackBtn").addEventListener("click", () => {
      stopFlowPlay();
      flowIdx = 7;
      renderFlowSim();
    });
    $("#flowSimResetBtn").addEventListener("click", () => {
      stopFlowPlay();
      flowIdx = 0;
      renderFlowSim();
    });

    renderFlowSim();

    // Auto-run sequential stage pulse once on first viewport entry
    let flowAutoPlayed = false;
    const fObs = new IntersectionObserver(
      (entries) => {
        if (!flowAutoPlayed && entries.some((e) => e.isIntersecting)) {
          flowAutoPlayed = true;
          fObs.disconnect();
          if (prefersReducedMotion()) {
            flowIdx = 5;
            renderFlowSim();
            return;
          }
          flowIdx = 0;
          renderFlowSim();
          let step = 0;
          const seq = setInterval(() => {
            if (flowTimer) {
              clearInterval(seq);
              return;
            }
            step += 1;
            if (step > 5) {
              clearInterval(seq);
              return;
            }
            flowIdx = step;
            renderFlowSim();
          }, 420);
        }
      },
      { threshold: 0.25 }
    );
    fObs.observe(host);
  })();

  // ---------- 2. Native Isolation Comparison Table ----------
  const sbBody = $("#sandboxCompareTable tbody");
  if (sbBody) {
    sbBody.innerHTML = DATA.sandboxComparison
      .map(
        (row) => `
      <tr>
        <td><strong>${row.capability}</strong><div style="font-size:11.5px; color:var(--text-muted); margin-top:2px;">${row.capabilityEn}</div></td>
        <td>
          <span class="${row.harnessDefault ? "pill-yes" : "pill-no"}">${row.harnessDefault ? "Native" : "Missing by Default"}</span>
          <div style="font-size:12.5px; color:var(--text-muted); margin-top:6px;">${row.harnessNote}</div>
        </td>
        <td>
          <span class="pill-yes">Host-Enforced</span>
          <div style="font-size:12.5px; color:var(--text); margin-top:6px;">${row.agpkgNote}</div>
        </td>
      </tr>`
      )
      .join("");
  }

  // ---------- 3. Dual-Layer Workflow Studio for ALL 12 Packages (11 Recipes + 1 Env Tool) ----------
  let selectedAgentId = DATA.agents[0].id;
  let activeCategory = "ALL";
  let wfMode = "dual";
  let wfStep = 0;
  let wfTimer = null;

  const sidebarList = $("#sidebarAgentList");
  const agentGrid = $("#agentGrid");

  function renderSidebarAgents() {
    if (!sidebarList) return;
    sidebarList.innerHTML = DATA.agents
      .map((a) => {
        const isSel = a.id === selectedAgentId;
        const badgeCls = a.kindGroup === "tool" ? "mcp" : "live";
        const badgeTxt = a.kindGroup === "tool" ? "ENV" : a.category;
        return `
          <button class="nav-item ${isSel ? "active" : ""}" data-select-agent="${a.id}">
            <span>${a.shortName}</span>
            <span class="nav-badge ${badgeCls}">${badgeTxt}</span>
          </button>
        `;
      })
      .join("");
    $$("[data-select-agent]", sidebarList).forEach((btn) => {
      btn.addEventListener("click", () => selectAgent(btn.dataset.selectAgent, true));
    });
  }

  function renderAgentGrid() {
    if (!agentGrid) return;
    const filtered = DATA.agents.filter((a) => (activeCategory === "ALL" ? true : a.category === activeCategory));
    agentGrid.innerHTML = filtered
      .map((a) => {
        const isSel = a.id === selectedAgentId;
        return `
          <button class="agent-tile ${isSel ? "selected" : ""}" data-tile-agent="${a.id}">
            <div class="agent-tile-head">
              <span class="agent-tile-name">${a.name}</span>
              <span class="nav-badge ${a.kindGroup === "tool" ? "mcp" : "live"}">${a.category}</span>
            </div>
            <div class="agent-tile-coord mono">${a.coord}</div>
            <div class="agent-tile-metric">${a.headlineMetric}</div>
          </button>
        `;
      })
      .join("");

    $$("[data-tile-agent]", agentGrid).forEach((btn) => {
      btn.addEventListener("click", () => selectAgent(btn.dataset.tileAgent, false));
    });
  }

  $$("#agentFilterBar .ctrl-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$("#agentFilterBar .ctrl-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      activeCategory = btn.dataset.filter;
      renderAgentGrid();
    });
  });

  function typeColor(t) {
    if (t === "ro") return "#38bdf8";
    if (t === "rw") return "#10b981";
    if (t === "firewall") return "#f59e0b";
    if (t === "verify") return "#a855f7";
    if (t === "store") return "#06b6d4";
    return "#6366f1";
  }

  function getCurrentAgent() {
    return DATA.agents.find((a) => a.id === selectedAgentId) || DATA.agents[0];
  }

  function maxWfSteps(agent) {
    if (wfMode === "upstream") return agent.upstreamFlow.length;
    if (wfMode === "agpkg") return agent.agpkgFlow.length;
    return Math.max(agent.upstreamFlow.length, agent.agpkgFlow.length);
  }

  function renderWorkflowSvg(agent) {
    const host = $("#wfSvgHost");
    if (!host) return;
    const showUp = wfMode === "dual" || wfMode === "upstream";
    const showAg = wfMode === "dual" || wfMode === "agpkg";
    const svgH = wfMode === "dual" ? 316 : 168;

    const drawTrack = (steps, yTop, trackLabel, trackColor, prefix) => {
      const count = steps.length;
      const totalW = 924;
      const gap = 26;
      const nodeW = Math.floor((totalW - gap * (count - 1)) / count);
      const nodeH = 84;
      const startX = 32;

      let out = `
        <text x="${startX}" y="${yTop - 12}" fill="${trackColor}" font-size="11.5" font-weight="800" letter-spacing="0.06em">
          ${trackLabel}
        </text>
      `;

      const centers = [];
      steps.forEach((st, i) => {
        const x = startX + i * (nodeW + gap);
        const y = yTop;
        centers.push({ cx: x + nodeW / 2, top: y, bottom: y + nodeH, x, y, w: nodeW, h: nodeH });
        const stepIdx = Math.min(wfStep, count - 1);
        const isAct = i === stepIdx;
        const c = typeColor(st.type);

        if (i < count - 1) {
          const x1 = x + nodeW;
          const x2 = x + nodeW + gap;
          const midY = y + nodeH / 2;
          const isLit = i < stepIdx;
          out += `<line x1="${x1}" y1="${midY}" x2="${x2}" y2="${midY}" stroke="${isLit ? trackColor : "var(--svg-grid-outer)"}" stroke-width="${isLit ? 2.6 : 2}" stroke-linecap="round"/>`;
        }

        const fill = isAct ? `${c}24` : "var(--svg-node-bg)";
        const stroke = isAct ? c : "var(--svg-node-stroke)";
        out += `
          <g class="node-card ${isAct ? "active" : ""}" data-wf-step="${i}">
            <rect class="node-rect" x="${x}" y="${y}" width="${nodeW}" height="${nodeH}" fill="${fill}" stroke="${stroke}" />
            <rect x="${x}" y="${y}" width="${nodeW}" height="4" rx="2" fill="${c}" opacity="${isAct ? 1 : 0.45}" />
            <text x="${x + 12}" y="${y + 24}" fill="${c}" font-size="10" font-weight="700" font-family="monospace">${prefix}${i + 1} · ${st.type.toUpperCase()}</text>
            <text x="${x + 12}" y="${y + 46}" fill="var(--text-strong)" font-size="12.5" font-weight="700">${escapeSvg(truncate(st.title, 26))}</text>
            <text x="${x + 12}" y="${y + 66}" fill="var(--text-muted)" font-size="10.5" font-family="monospace">${escapeSvg(truncate(st.role, 30))}</text>
          </g>
        `;
      });

      return { markup: out, centers };
    };

    let svgBody = "";
    let upRes = null;
    let agRes = null;

    if (showUp) {
      upRes = drawTrack(
        agent.upstreamFlow,
        36,
        "LAYER A · UPSTREAM OFFICIAL WORKFLOW",
        "#38bdf8",
        "U"
      );
      svgBody += upRes.markup;
    }

    if (showAg) {
      const yAg = showUp ? 198 : 36;
      agRes = drawTrack(
        agent.agpkgFlow,
        yAg,
        "LAYER B · AGPKG ISOLATION & OVERLAY",
        "#10b981",
        "A"
      );
      svgBody += agRes.markup;
    }

    if (showUp && showAg && upRes && agRes) {
      const n = Math.min(upRes.centers.length, agRes.centers.length);
      for (let i = 0; i < n; i++) {
        const u = upRes.centers[i];
        const a = agRes.centers[i];
        const isCurrent = i === Math.min(wfStep, n - 1);
        svgBody += `
          <path fill="none" stroke="${isCurrent ? "#f59e0b" : "#6366f1"}" stroke-width="${isCurrent ? 2.2 : 1.4}" stroke-dasharray="4 4" opacity="${isCurrent ? 0.95 : 0.3}"
            d="M ${u.cx} ${u.bottom + 2} C ${u.cx} ${u.bottom + 36}, ${a.cx} ${a.top - 36}, ${a.cx} ${a.top - 18}" />
        `;
      }
      svgBody += `
        <rect x="32" y="138" width="924" height="28" rx="8" fill="var(--svg-bar-bg)" stroke="rgba(245,158,11,0.35)" />
        <text x="494" y="156" text-anchor="middle" fill="var(--svg-bar-text)" font-size="11" font-weight="700" font-family="monospace">
          agpkg Control Plane Bridge: agpkg.toml + upstream.lock  ⇄  Isolated env  ⇄  Native Harness Sandbox + Worktree  ⇄  SHA-256 Verify + apply
        </text>
      `;
    }

    host.innerHTML = `<svg viewBox="0 0 988 ${svgH}" role="img" aria-label="${escapeSvg(agent.name)} dual-layer workflow">${svgBody}</svg>`;

    $$("[data-wf-step]", host).forEach((el) => {
      el.addEventListener("click", () => {
        stopWfPlay();
        wfStep = Number(el.dataset.wfStep);
        updateWfNarration(agent);
        renderWorkflowSvg(agent);
      });
    });
  }

  function updateWfNarration(agent) {
    const total = maxWfSteps(agent);
    const uIdx = Math.min(wfStep, agent.upstreamFlow.length - 1);
    const aIdx = Math.min(wfStep, agent.agpkgFlow.length - 1);
    const u = agent.upstreamFlow[uIdx];
    const a = agent.agpkgFlow[aIdx];

    if (wfMode === "upstream") {
      $("#wfStepTitle").textContent = `[Upstream U${uIdx + 1}] ${u.title} (${u.role})`;
      $("#wfStepDesc").textContent = u.desc;
    } else if (wfMode === "agpkg") {
      $("#wfStepTitle").textContent = `[agpkg A${aIdx + 1}] ${a.title} (${a.role})`;
      $("#wfStepDesc").textContent = a.desc;
    } else {
      $("#wfStepTitle").textContent = `Stage ${wfStep + 1} — Upstream "${u.title}" ⇄ agpkg "${a.title}"`;
      $("#wfStepDesc").textContent = `Upstream: ${u.desc} | agpkg: ${a.desc}`;
    }
    $("#wfStepCounter").textContent = `${wfStep + 1} / ${total}`;
  }

  function renderStudioDetails(agent) {
    $("#studioName").textContent = agent.name;
    $("#studioTier").textContent = agent.tier;
    $("#studioPackaging").textContent = agent.packaging;
    $("#studioCoord").textContent = agent.coord + (agent.parent ? `  (derived from ${agent.parent})` : "");
    $("#studioSummary").textContent = agent.summary;
    $("#studioWhyAgpkg").textContent = agent.whyAgpkg;
    $("#studioBenchmark").textContent = agent.benchmarkNote;

    const pills = [
      `<span class="pill-cyan mono">workspace: ${agent.workspaceMode}</span>`,
      `<span class="pill-amber mono">sandbox: ${agent.sandbox}</span>`,
      `<span class="pill-yes mono">mode: ${agent.integrationMode}</span>`,
    ];
    if (agent.upstreamRef) {
      pills.push(`<span class="nav-badge mono">upstream.lock: ${agent.upstreamRef.slice(0, 10)}</span>`);
    }
    if (agent.shims.length) {
      pills.push(`<span class="nav-badge mono">shims: ${agent.shims.join(", ")}</span>`);
    }
    if (agent.mcp.length) {
      pills.push(`<span class="nav-badge mcp mono">env.mcp: ${agent.mcp.join(", ")}</span>`);
    }
    $("#studioMetaPills").innerHTML = pills.join("");

    $("#studioUpstreamLinkWrap").innerHTML = agent.upstreamRepo
      ? `<a class="icon-btn" href="${agent.upstreamRepo}" target="_blank" rel="noopener">Upstream Repo ↗</a>`
      : `<span class="nav-badge live">Built-in Local Reference</span>`;

    $("#studioRolesGrid").innerHTML = agent.roles
      .map((r) => {
        const roTags = r.ro.map((p) => `<span class="pill-amber mono">RO: ${p}</span>`).join("");
        const hidTags = r.hidden.map((p) => `<span class="pill-no mono">HIDDEN: ${p}</span>`).join("");
        const skillTag = r.skills > 0 ? `<span class="pill-cyan mono">${r.skills} upstream cards</span>` : "";
        return `
          <div class="role-card">
            <div class="role-card-head">
              <span class="role-id mono">Phase ${r.phase} · @${r.id}</span>
              <span class="${r.readonly ? "pill-cyan" : "pill-yes"} mono">${r.runner}</span>
            </div>
            <p class="role-desc">${r.desc}</p>
            <div class="firewall-tags">
              ${skillTag}
              ${roTags}
              ${hidTags}
              ${!roTags && !hidTags && !skillTag ? `<span class="nav-badge mono">${r.readonly ? "strictly read-only" : "isolated worktree"}</span>` : ""}
            </div>
          </div>
        `;
      })
      .join("");

    const pkgDir =
      agent.kindGroup === "tool"
        ? `tools/${agent.shortName}`
        : agent.parent
          ? `recipes/derivatives/${agent.shortName}`
          : `recipes/${agent.shortName}`;
    const scriptHint = agent.parent ? "" : `   # or: bash ${pkgDir}/install.sh`;
    const envCmd = agent.upstreamRepo
      ? `# 1. Conda-style isolated install (config + upstream.lock + .venv + shims + env [[mcp]])\n` +
        `agpkg install ${agent.shortName}${scriptHint}\n` +
        `agpkg env inspect ${agent.shortName} --json\n\n`
      : "";
    $("#studioCmdCode").textContent =
      envCmd +
      `# ${envCmd ? "2" : "1"}. Run isolated workflow & land verified patch (zero global pollution)\n` +
      `agpkg playbook ${agent.coord}\n` +
      (agent.kindGroup === "tool"
        ? `agpkg project init --target . -t ${pkgDir} && agpkg sync --target . --json`
        : `agpkg run ${agent.coord} --target . --task "Your goal"\n` +
          `agpkg apply <run_id> --check && agpkg apply <run_id> --branch feat/${agent.shortName}`);

    renderWorkflowSvg(agent);
    updateWfNarration(agent);
  }

  function stopWfPlay() {
    if (wfTimer) {
      clearInterval(wfTimer);
      wfTimer = null;
      $("#wfPlayBtn").textContent = "▶ Play Dual-Layer Flow";
    }
  }

  function selectAgent(id, scrollToStudio) {
    stopWfPlay();
    selectedAgentId = id;
    wfStep = 0;
    if (sidebarList) {
      $$("[data-select-agent]", sidebarList).forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.selectAgent === id);
      });
    }
    if (agentGrid) {
      $$("[data-tile-agent]", agentGrid).forEach((btn) => {
        btn.classList.toggle("selected", btn.dataset.tileAgent === id);
      });
    }
    renderStudioDetails(getCurrentAgent());
    if (scrollToStudio) {
      $("#workflowStudioPanel").scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
    }
  }

  $("#wfPlayBtn").addEventListener("click", () => {
    if (wfTimer) {
      stopWfPlay();
      return;
    }
    const agent = getCurrentAgent();
    const total = maxWfSteps(agent);
    wfStep = 0;
    renderWorkflowSvg(agent);
    updateWfNarration(agent);
    $("#wfPlayBtn").textContent = "⏸ Pause";
    wfTimer = setInterval(() => {
      if (wfStep >= total - 1) {
        stopWfPlay();
        return;
      }
      wfStep += 1;
      renderWorkflowSvg(agent);
      updateWfNarration(agent);
    }, 1600);
  });

  $("#wfStepBtn").addEventListener("click", () => {
    stopWfPlay();
    const agent = getCurrentAgent();
    wfStep = (wfStep + 1) % maxWfSteps(agent);
    renderWorkflowSvg(agent);
    updateWfNarration(agent);
  });

  $("#wfResetBtn").addEventListener("click", () => {
    stopWfPlay();
    wfStep = 0;
    const agent = getCurrentAgent();
    renderWorkflowSvg(agent);
    updateWfNarration(agent);
  });

  $$("#wfViewModeGroup .ctrl-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      stopWfPlay();
      $$("#wfViewModeGroup .ctrl-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      wfMode = btn.dataset.mode;
      wfStep = 0;
      const agent = getCurrentAgent();
      renderWorkflowSvg(agent);
      updateWfNarration(agent);
    });
  });

  renderSidebarAgents();
  renderAgentGrid();
  renderStudioDetails(getCurrentAgent());

  // ---------- 4. Benchmarks Dashboard ----------
  const benchGrid = $("#benchmarksGrid");
  if (benchGrid) {
    benchGrid.innerHTML = DATA.benchmarks
      .map((b) => {
        const pctA = Math.min(100, Math.round((b.armA.value / b.maxVal) * 100));
        const pctB = Math.min(100, Math.round((b.armB.value / b.maxVal) * 100));
        return `
          <div class="bench-card">
            <div class="bench-head">
              <div>
                <div class="bench-title">${b.title}</div>
                <div class="bench-sub">${b.subtitle}</div>
              </div>
              <span class="pill-yes">${b.badge}</span>
            </div>
            <div class="bar-row">
              <div class="bar-label">
                <span>${b.armA.label}</span>
                <span class="mono">${b.armA.display}</span>
              </div>
              <div class="bar-track"><div class="bar-fill a" data-width="${pctA}%"></div></div>
            </div>
            <div class="bar-row">
              <div class="bar-label">
                <strong style="color:var(--text-strong)">${b.armB.label}</strong>
                <strong class="mono" style="color:var(--accent-2)">${b.armB.display}</strong>
              </div>
              <div class="bar-track"><div class="bar-fill b" data-width="${pctB}%"></div></div>
            </div>
          </div>
        `;
      })
      .join("");

    const revealBars = () => {
      $$(".bar-fill", benchGrid).forEach((bar) => {
        bar.style.width = bar.dataset.width;
      });
    };

    if (prefersReducedMotion()) {
      revealBars();
    } else {
      const barObserver = new IntersectionObserver(
        (entries) => {
          if (entries.some((e) => e.isIntersecting)) {
            revealBars();
            barObserver.disconnect();
          }
        },
        { threshold: 0.15 }
      );
      barObserver.observe(benchGrid);
    }
  }

  // ---------- 5. Harnesses Grid ----------
  const harnessGrid = $("#harnessGrid");
  if (harnessGrid) {
    harnessGrid.innerHTML = DATA.harnesses
      .map(
        (h) => `
      <div class="harness-card">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
          <strong style="font-size:15px; color:var(--text-strong);">${h.name}</strong>
          <span class="nav-badge live mono">${h.cli}</span>
        </div>
        <div style="font-size:12.5px; color:var(--accent-2); margin-bottom:6px;" class="mono">${h.subagentMechanism}</div>
        <p style="font-size:12.5px; color:var(--text-muted); margin:0 0 8px;"><strong>Native Sandbox &amp; Permissions:</strong> ${h.nativeSandbox}</p>
        <p style="font-size:12.5px; color:var(--text); margin:0 0 8px;"><strong>agpkg Layer:</strong> ${h.agpkgEnhancement}</p>
        <div style="font-size:12px; color:var(--emerald-ink);">✓ ${h.liveProof}</div>
      </div>`
      )
      .join("");
  }

  // ---------- 6. Cmd+K Instant Search ----------
  const searchModal = $("#searchModal");
  const searchInput = $("#searchInput");
  const searchResults = $("#searchResults");

  const jumpTo = (sel) => {
    const el = $(sel);
    if (el) el.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth" });
  };

  const searchItems = [
    ...DATA.agents.map((a) => ({
      title: `${a.name} (${a.coord})`,
      tag: a.category,
      keywords: `${a.name} ${a.shortName} ${a.coord} ${a.summary} ${a.packaging}`.toLowerCase(),
      action: () => selectAgent(a.id, true),
    })),
    { title: "Interactive 6-Axis Capability Radar", tag: "Benchmarks", keywords: "radar 6-axis upstream parity normalization official direct", action: () => jumpTo("#radar-explorer") },
    { title: "Systems Blueprint & Trust Boundaries", tag: "Core", keywords: "architecture blueprint host sandbox sha256 gate flow boundary", action: () => jumpTo("#architecture") },
    { title: "FLOW.md Stage Visualizer & Tamper Rollback", tag: "Flow", keywords: "flow stage pulse checkpoint rollback security speed shrink", action: () => jumpTo("#flow-algebra") },
    { title: "Isolation Boundaries & Host Verification", tag: "Security", keywords: "sandbox worktree sha256 hidden harness native why", action: () => jumpTo("#why-sandbox") },
    { title: "257-Run Benchmarks Observatory", tag: "Benchmarks", keywords: "benchmark parity nanolize rba researchboost speedup packaging", action: () => jumpTo("#benchmarks") },
    { title: "4 Native Harness Adapters", tag: "Harnesses", keywords: "claude codex dsh agy antigravity adapter", action: () => jumpTo("#harnesses") },
    { title: "Installation & CLI Quickstart", tag: "CLI", keywords: "quickstart cli install doctor freeze verify lineage", action: () => jumpTo("#quickstart") },
  ];

  function renderSearchHits(query) {
    const q = query.trim().toLowerCase();
    const hits = q
      ? searchItems.filter((it) => it.keywords.includes(q) || it.title.toLowerCase().includes(q))
      : searchItems.slice(0, 8);
    searchResults.innerHTML = hits.length
      ? hits
          .map(
            (h, idx) => `
          <button class="search-hit" data-hit-idx="${idx}">
            <span>${h.title}</span>
            <span class="nav-badge">${h.tag}</span>
          </button>`
          )
          .join("")
      : `<div style="padding:14px; color:var(--text-muted); font-size:13px;">No matching docs or packages.</div>`;
    $$("[data-hit-idx]", searchResults).forEach((btn, i) => {
      btn.addEventListener("click", () => {
        closeSearch();
        hits[i].action();
      });
    });
  }

  function openSearch() {
    searchModal.classList.add("open");
    searchInput.value = "";
    renderSearchHits("");
    setTimeout(() => searchInput.focus(), 20);
  }
  function closeSearch() {
    searchModal.classList.remove("open");
  }

  $("#openSearchBtn").addEventListener("click", openSearch);
  searchModal.addEventListener("click", (e) => {
    if (e.target === searchModal) closeSearch();
  });
  searchInput.addEventListener("input", () => renderSearchHits(searchInput.value));
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      searchModal.classList.contains("open") ? closeSearch() : openSearch();
    } else if (e.key === "Escape") {
      closeSearch();
      if (figLightbox) figLightbox.classList.remove("open");
    }
  });

  // ---------- 6b. Benchmark Observatory Tabs & Lightbox ----------
  const obsTabs = $$("[data-obs-view]");
  const obsPanels = $$("[data-obs-panel]");
  obsTabs.forEach((btn) => {
    btn.addEventListener("click", () => {
      const view = btn.getAttribute("data-obs-view") || "all";
      obsTabs.forEach((b) => b.classList.toggle("active", b === btn));
      obsPanels.forEach((panel) => {
        const key = panel.getAttribute("data-obs-panel");
        panel.classList.toggle("hidden", view !== "all" && key !== view);
      });
    });
  });

  const figLightbox = $("#figLightbox");
  const figLightboxImg = $("#figLightboxImg");
  if (figLightbox && figLightboxImg) {
    $$("[data-lightbox-src]").forEach((el) => {
      el.addEventListener("click", () => {
        figLightboxImg.src = el.getAttribute("data-lightbox-src") || "";
        figLightboxImg.alt = el.getAttribute("data-lightbox-alt") || "";
        figLightbox.classList.add("open");
      });
    });
    figLightbox.addEventListener("click", () => figLightbox.classList.remove("open"));
  }

  // ---------- 7. Right ToC Scroll Spy ----------
  const tocLinks = $$(".toc a");
  const sections = $$("section.doc-section");
  const spy = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          const id = "#" + entry.target.id;
          tocLinks.forEach((a) => a.classList.toggle("active", a.getAttribute("href") === id));
        }
      });
    },
    { rootMargin: "-25% 0px -65% 0px" }
  );
  sections.forEach((sec) => spy.observe(sec));

  // ---------- Helpers ----------
  function truncate(str, max) {
    return str.length > max ? str.slice(0, max - 1) + "…" : str;
  }
  function escapeSvg(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }
})();
