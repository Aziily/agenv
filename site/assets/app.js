// Interactive animation engine & UI controller for the SGLang-style agenv docs site.
(() => {
  const DATA = window.AGENV_SITE_DATA;
  if (!DATA) return;

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  // ---------- Theme Toggle ----------
  const themeBtn = $("#themeToggleBtn");
  const applyTheme = (theme) => {
    document.documentElement.setAttribute("data-theme", theme);
    themeBtn.textContent = theme === "dark" ? "☀️ Light" : "🌙 Dark";
    localStorage.setItem("agenv-docs-theme", theme);
  };
  applyTheme(localStorage.getItem("agenv-docs-theme") || "dark");
  themeBtn.addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    applyTheme(cur === "dark" ? "light" : "dark");
  });

  // ---------- Smooth Jump Tabs ----------
  $$(".top-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$(".top-tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const target = $(btn.dataset.jump);
      if (target) target.scrollIntoView({ behavior: "smooth" });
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

  // ---------- 1. Hero Interactive Architecture Animator ----------
  const ARCH_STEPS = [
    {
      title: "Step 1 — Host Harness Receives Goal & Reads Playbook",
      desc: "主 Agent（Claude / Codex / DSH / Antigravity）保持 100% 原生推理能力，执行 agenv registry 与 agenv playbook <coord> 获取工作流角色拓扑与防火边界。",
      activeNode: 0,
      wireIdx: -1,
    },
    {
      title: "Step 2 — agenv prepare Provisions Ephemeral Worktree & BOOT*.md",
      desc: "agenv 从 $AGENV_HOME/store/<40-char-sha> 物化上游 Skill Cards / 隔离 Shim / 项目级 MCP，并切出独立 git-worktree 或 ro-snapshot 与极简 BOOT-<role>.md。",
      activeNode: 1,
      wireIdx: 0,
    },
    {
      title: "Step 3 — Native Subagent Dispatch (agenv-runner-ro / agenv-runner)",
      desc: "主 Agent 仅传入 boot_doc_path，按角色只读属性分派原生只读子代理（agenv-runner-ro）或可写子代理（agenv-runner），隔离父上下文且零第三方 Agent 框架。",
      activeNode: 2,
      wireIdx: 1,
    },
    {
      title: "Step 4 — agenv freeze Locks Judge & OS Sandbox Enforces Firewalls",
      desc: "跨阶段调用 agenv freeze 生成 SHA-256 哈希清单；所有命令经 agenv exec 进入 Linux bwrap / macOS Seatbelt / Docker：锁死只读裁判、隐藏机密目录、阻断硬链接/父目录重命名/跨进程信号。",
      activeNode: 3,
      wireIdx: 2,
    },
    {
      title: "Step 5 — Sandboxed Deterministic Verify (Anti-Tamper Gate)",
      desc: "agenv verify 先校验全部冻结文件 SHA-256（1 字节篡改即 FAIL_TAMPERED），再以零 LLM API Key 白名单环境在沙箱内独立运行 verify_command / 4-Gate A-B-A。",
      activeNode: 4,
      wireIdx: 3,
    },
    {
      title: "Step 6 — Zero-Residue Cleanup (agenv finish --cleanup)",
      desc: "自动清理临时 worktree、卸载项目级 MCP 并从 0600 备份无损还原原配置、回收后台进程，确保原仓库与宿主机 ~/.claude / ~/.codex / ~/.dsh / ~/.gemini 零污染。",
      activeNode: 5,
      wireIdx: 4,
    },
  ];

  const ARCH_NODES = [
    { x: 24, y: 74, w: 138, h: 86, label: "Host Harness", sub: "Claude·Codex·DSH·Agy", accent: "#6366f1" },
    { x: 186, y: 74, w: 138, h: 86, label: "agenv prepare", sub: "Worktree + BOOT*.md", accent: "#06b6d4" },
    { x: 348, y: 74, w: 138, h: 86, label: "Native Subagent", sub: "runner-ro / runner", accent: "#8b5cf6" },
    { x: 510, y: 74, w: 146, h: 86, label: "OS Sandbox", sub: "bwrap·Seatbelt·Docker", accent: "#f59e0b" },
    { x: 680, y: 74, w: 138, h: 86, label: "Frozen Verify", sub: "SHA-256 + 4-Gate", accent: "#10b981" },
    { x: 842, y: 74, w: 122, h: 86, label: "Zero Cleanup", sub: "0 Pollution · 0 Leak", accent: "#22d3ee" },
  ];

  let archStep = 0;
  let archTimer = null;

  function renderArchSvg() {
    const host = $("#archSvgHost");
    const wires = [];
    for (let i = 0; i < ARCH_NODES.length - 1; i++) {
      const a = ARCH_NODES[i];
      const b = ARCH_NODES[i + 1];
      const x1 = a.x + a.w;
      const y1 = a.y + a.h / 2;
      const x2 = b.x;
      const y2 = b.y + b.h / 2;
      const isActive = i <= archStep - 1;
      wires.push(
        `<path id="arch-wire-${i}" class="flow-wire ${isActive ? "animated" : ""}" d="M ${x1} ${y1} L ${x2} ${y2}" />`
      );
    }

    const nodes = ARCH_NODES.map((n, idx) => {
      const isAct = idx === archStep;
      const fill = isAct ? "rgba(99,102,241,0.18)" : "rgba(15,23,42,0.55)";
      const stroke = isAct ? n.accent : "rgba(148,163,184,0.28)";
      return `
        <g class="node-card ${isAct ? "active" : ""}" data-arch-idx="${idx}">
          <rect class="node-rect" x="${n.x}" y="${n.y}" width="${n.w}" height="${n.h}" fill="${fill}" stroke="${stroke}" />
          <circle cx="${n.x + 16}" cy="${n.y + 18}" r="5" fill="${n.accent}" />
          <text x="${n.x + 28}" y="${n.y + 22}" fill="var(--text-muted)" font-size="10.5" font-weight="700" font-family="monospace">0${idx + 1}</text>
          <text x="${n.x + n.w / 2}" y="${n.y + 49}" text-anchor="middle" fill="var(--text-strong)" font-size="13" font-weight="700">${n.label}</text>
          <text x="${n.x + n.w / 2}" y="${n.y + 69}" text-anchor="middle" fill="var(--text-muted)" font-size="10.5">${n.sub}</text>
        </g>
      `;
    }).join("");

    // Animated packet along current wire
    const wireIdx = ARCH_STEPS[archStep].wireIdx;
    let packetMarkup = "";
    if (wireIdx >= 0) {
      const a = ARCH_NODES[wireIdx];
      const b = ARCH_NODES[wireIdx + 1];
      const cx = (a.x + a.w + b.x) / 2;
      const cy = a.y + a.h / 2;
      packetMarkup = `
        <circle class="packet-dot" r="6" fill="#22d3ee" cx="${cx}" cy="${cy}">
          <animate attributeName="cx" from="${a.x + a.w}" to="${b.x}" dur="0.9s" repeatCount="indefinite" />
        </circle>
      `;
    }

    host.innerHTML = `
      <svg viewBox="0 0 988 214" role="img" aria-label="agenv dynamic architecture flow">
        <defs>
          <linearGradient id="shieldBar" x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stop-color="#6366f1" stop-opacity="0.16" />
            <stop offset="50%" stop-color="#f59e0b" stop-opacity="0.22" />
            <stop offset="100%" stop-color="#10b981" stop-opacity="0.18" />
          </linearGradient>
        </defs>
        <rect x="24" y="16" width="940" height="36" rx="10" fill="url(#shieldBar)" stroke="rgba(148,163,184,0.22)" />
        <text x="494" y="39" text-anchor="middle" fill="var(--text-strong)" font-size="12" font-weight="600">
          Host Global Dotfiles Untouched (~/.claude · ~/.codex · ~/.dsh · ~/.gemini · ~/.ssh)  |  Pinned 40-char SHA Store ($AGENV_HOME)
        </text>
        ${wires.join("")}
        ${nodes}
        ${packetMarkup}
        <text x="494" y="196" text-anchor="middle" fill="var(--text-muted)" font-size="11.5">
          Click any stage card above or press ▶ Play Animation to step through the full control-plane lifecycle
        </text>
      </svg>
    `;

    $$("[data-arch-idx]", host).forEach((el) => {
      el.addEventListener("click", () => {
        stopArchPlay();
        archStep = Number(el.dataset.archIdx);
        updateArchView();
      });
    });
  }

  function updateArchView() {
    renderArchSvg();
    const s = ARCH_STEPS[archStep];
    $("#archStepTitle").textContent = s.title;
    $("#archStepDesc").textContent = s.desc;
    $("#archStepCounter").textContent = `${archStep + 1} / ${ARCH_STEPS.length}`;
  }

  function stopArchPlay() {
    if (archTimer) {
      clearInterval(archTimer);
      archTimer = null;
      $("#archPlayBtn").textContent = "▶ Play Animation";
    }
  }

  $("#archPlayBtn").addEventListener("click", () => {
    if (archTimer) {
      stopArchPlay();
      return;
    }
    $("#archPlayBtn").textContent = "⏸ Pause";
    archTimer = setInterval(() => {
      archStep = (archStep + 1) % ARCH_STEPS.length;
      updateArchView();
    }, 2200);
  });
  $("#archStepBtn").addEventListener("click", () => {
    stopArchPlay();
    archStep = (archStep + 1) % ARCH_STEPS.length;
    updateArchView();
  });
  $("#archResetBtn").addEventListener("click", () => {
    stopArchPlay();
    archStep = 0;
    updateArchView();
  });

  updateArchView();

  // ---------- 2. Why OS Sandbox Comparison Table ----------
  const sbBody = $("#sandboxCompareTable tbody");
  sbBody.innerHTML = DATA.sandboxComparison
    .map(
      (row) => `
      <tr>
        <td><strong>${row.capability}</strong><div style="font-size:11.5px; color:var(--text-muted); margin-top:2px;">${row.capabilityEn}</div></td>
        <td>
          <span class="${row.harnessDefault ? "pill-yes" : "pill-no"}">${row.harnessDefault ? "原生支持" : "默认缺失"}</span>
          <div style="font-size:12.5px; color:var(--text-muted); margin-top:6px;">${row.harnessNote}</div>
        </td>
        <td>
          <span class="pill-yes">内核级强制保障</span>
          <div style="font-size:12.5px; color:var(--text); margin-top:6px;">${row.agenvNote}</div>
        </td>
      </tr>`
    )
    .join("");

  // ---------- 3. Dual-Layer Workflow Studio for ALL 13 Agents ----------
  let selectedAgentId = DATA.agents[0].id;
  let activeCategory = "ALL";
  let wfMode = "dual";
  let wfStep = 0;
  let wfTimer = null;

  const sidebarList = $("#sidebarAgentList");
  const agentGrid = $("#agentGrid");

  function renderSidebarAgents() {
    sidebarList.innerHTML = DATA.agents
      .map((a) => {
        const isSel = a.id === selectedAgentId;
        const badgeCls = a.kindGroup === "tool" ? "mcp" : "live";
        const badgeTxt = a.kindGroup === "tool" ? "MCP" : a.category;
        return `
          <button class="nav-item ${isSel ? "active" : ""}" data-select-agent="${a.id}">
            <span>${a.shortName}</span>
            <span class="nav-badge ${badgeCls}">${badgeTxt}</span>
          </button>
        `;
      })
      .join("");
    $$("[data-select-agent]", sidebarList).forEach((btn) => {
      btn.addEventListener("click", () => {
        selectAgent(btn.dataset.selectAgent, true);
      });
    });
  }

  function renderAgentGrid() {
    const filtered = DATA.agents.filter((a) => {
      if (activeCategory === "ALL") return true;
      if (activeCategory === "Research") return a.category === "Research" || a.category === "Science";
      if (activeCategory === "Security") return a.category === "Security" || a.category === "Verify";
      return a.category === activeCategory;
    });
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
    if (wfMode === "agenv") return agent.agenvFlow.length;
    return Math.max(agent.upstreamFlow.length, agent.agenvFlow.length);
  }

  function renderWorkflowSvg(agent) {
    const host = $("#wfSvgHost");
    const showUp = wfMode === "dual" || wfMode === "upstream";
    const showAg = wfMode === "dual" || wfMode === "agenv";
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
          out += `<path class="flow-wire ${isLit ? "animated" : ""}" d="M ${x1} ${midY} L ${x2} ${midY}" />`;
          if (i === stepIdx - 1) {
            out += `
              <circle class="packet-dot" r="5" fill="${trackColor}" cy="${midY}" cx="${x1}">
                <animate attributeName="cx" from="${x1}" to="${x2}" dur="0.85s" repeatCount="indefinite" />
              </circle>
            `;
          }
        }

        const fill = isAct ? `${c}24` : "rgba(15,23,42,0.55)";
        const stroke = isAct ? c : "rgba(148,163,184,0.28)";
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
        "LAYER A · UPSTREAM OFFICIAL WORKFLOW（它本身是如何运行的）",
        "#38bdf8",
        "U"
      );
      svgBody += upRes.markup;
    }

    if (showAg) {
      const yAg = showUp ? 198 : 36;
      agRes = drawTrack(
        agent.agenvFlow,
        yAg,
        "LAYER B · AGENV INTEGRATION OVERLAY（又是如何被 AGENV 接入与隔离的）",
        "#10b981",
        "A"
      );
      svgBody += agRes.markup;
    }

    // Animated vertical mapping connectors in Dual-Layer mode
    if (showUp && showAg && upRes && agRes) {
      const n = Math.min(upRes.centers.length, agRes.centers.length);
      for (let i = 0; i < n; i++) {
        const u = upRes.centers[i];
        const a = agRes.centers[i];
        const isCurrent = i === Math.min(wfStep, n - 1);
        svgBody += `
          <path class="flow-wire mapping" style="opacity:${isCurrent ? 0.95 : 0.35}; stroke:${isCurrent ? "#f59e0b" : "#6366f1"}"
            d="M ${u.cx} ${u.bottom + 2} C ${u.cx} ${u.bottom + 36}, ${a.cx} ${a.top - 36}, ${a.cx} ${a.top - 18}" />
        `;
        if (isCurrent) {
          svgBody += `
            <circle class="packet-dot" r="4.5" fill="#f59e0b" cx="${u.cx}" cy="${u.bottom + 10}">
              <animate attributeName="cy" from="${u.bottom + 4}" to="${a.top - 20}" dur="1.1s" repeatCount="indefinite" />
            </circle>
          `;
        }
      }
      svgBody += `
        <rect x="32" y="138" width="924" height="28" rx="8" fill="rgba(245,158,11,0.1)" stroke="rgba(245,158,11,0.35)" />
        <text x="494" y="156" text-anchor="middle" fill="#fbbf24" font-size="11" font-weight="700" font-family="monospace">
          agenv Control Plane Bridge: SHA-Pinned Store  ⇄  BOOT-&lt;role&gt;.md  ⇄  OS Sandbox (bwrap / Seatbelt / Docker)  ⇄  SHA-256 Frozen Judge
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
    const aIdx = Math.min(wfStep, agent.agenvFlow.length - 1);
    const u = agent.upstreamFlow[uIdx];
    const a = agent.agenvFlow[aIdx];

    if (wfMode === "upstream") {
      $("#wfStepTitle").textContent = `[Upstream U${uIdx + 1}] ${u.title} (${u.role})`;
      $("#wfStepDesc").textContent = u.desc;
    } else if (wfMode === "agenv") {
      $("#wfStepTitle").textContent = `[agenv A${aIdx + 1}] ${a.title} (${a.role})`;
      $("#wfStepDesc").textContent = a.desc;
    } else {
      $("#wfStepTitle").textContent = `Stage ${wfStep + 1} — 上游「${u.title}」 ⇄ agenv「${a.title}」`;
      $("#wfStepDesc").textContent = `上游原生：${u.desc} ｜ agenv 接入：${a.desc}`;
    }
    $("#wfStepCounter").textContent = `${wfStep + 1} / ${total}`;
  }

  function renderStudioDetails(agent) {
    $("#studioName").textContent = agent.name;
    $("#studioTier").textContent = agent.tier;
    $("#studioPackaging").textContent = agent.packaging;
    $("#studioCoord").textContent = agent.coord + (agent.parent ? `  (derived from ${agent.parent})` : "");
    $("#studioSummary").textContent = agent.summary;
    $("#studioWhyAgenv").textContent = agent.whyAgenv;
    $("#studioBenchmark").textContent = agent.benchmarkNote;

    const pills = [
      `<span class="pill-cyan mono">workspace: ${agent.workspaceMode}</span>`,
      `<span class="pill-amber mono">sandbox: ${agent.sandbox}</span>`,
      `<span class="pill-yes mono">mode: ${agent.integrationMode}</span>`,
    ];
    if (agent.upstreamRef) {
      pills.push(`<span class="nav-badge mono">SHA: ${agent.upstreamRef.slice(0, 10)}</span>`);
    }
    if (agent.shims.length) {
      pills.push(`<span class="nav-badge mono">shims: ${agent.shims.join(", ")}</span>`);
    }
    if (agent.mcp.length) {
      pills.push(`<span class="nav-badge mcp mono">MCP: ${agent.mcp.join(", ")}</span>`);
    }
    $("#studioMetaPills").innerHTML = pills.join("");

    $("#studioUpstreamLinkWrap").innerHTML = agent.upstreamRepo
      ? `<a class="icon-btn" href="${agent.upstreamRepo}" target="_blank" rel="noopener">Upstream Repo ↗</a>`
      : `<span class="nav-badge live">Built-in Local Reference</span>`;

    // Roles & Firewall Cards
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

    const firstRole = agent.roles[0]?.id || "worker";
    const envCmd = agent.upstreamRepo
      ? `agenv env create ${agent.kindGroup === "tool" ? `tools/${agent.shortName}/agenv.toml` : agent.shortName} --json\n`
      : "";
    $("#studioCmdCode").textContent =
      `# 1. Inspect playbook & role topology\n` +
      `agenv playbook ${agent.coord}\n` +
      (envCmd ? `# 2. Provision isolated pinned runtime\n${envCmd}` : "") +
      `# 3. Prepare role contract & run inside OS sandbox\n` +
      `agenv prepare ${agent.coord}@${firstRole} --target . --json\n` +
      `agenv freeze <run_id> --json\n` +
      `agenv verify <run_id> --json && agenv finish <run_id> --cleanup --json`;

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
    renderSidebarAgents();
    renderAgentGrid();
    renderStudioDetails(getCurrentAgent());
    if (scrollToStudio) {
      $("#workflowStudioPanel").scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  $("#wfPlayBtn").addEventListener("click", () => {
    if (wfTimer) {
      stopWfPlay();
      return;
    }
    const agent = getCurrentAgent();
    $("#wfPlayBtn").textContent = "⏸ Pause";
    wfTimer = setInterval(() => {
      wfStep = (wfStep + 1) % maxWfSteps(agent);
      renderWorkflowSvg(agent);
      updateWfNarration(agent);
    }, 2200);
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

  // Animate bars smoothly when visible
  const barObserver = new IntersectionObserver(
    (entries) => {
      entries.forEach((e) => {
        if (e.isIntersecting) {
          $$(".bar-fill", e.target).forEach((bar) => {
            bar.style.width = bar.dataset.width;
          });
        }
      });
    },
    { threshold: 0.2 }
  );
  barObserver.observe(benchGrid);

  // ---------- 5. Harnesses Grid ----------
  $("#harnessGrid").innerHTML = DATA.harnesses
    .map(
      (h) => `
      <div class="harness-card">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
          <strong style="font-size:15px; color:var(--text-strong);">${h.name}</strong>
          <span class="nav-badge live mono">${h.cli}</span>
        </div>
        <div style="font-size:12.5px; color:var(--accent-2); margin-bottom:6px;" class="mono">${h.subagentMechanism}</div>
        <p style="font-size:12.5px; color:var(--text-muted); margin:0 0 8px;"><strong>默认沙盒局限：</strong>${h.nativeSandbox}</p>
        <p style="font-size:12.5px; color:var(--text); margin:0 0 8px;"><strong>agenv 增强：</strong>${h.agenvEnhancement}</p>
        <div style="font-size:12px; color:var(--emerald);">✓ ${h.liveProof}</div>
      </div>`
    )
    .join("");

  // ---------- 6. Cmd+K Instant Search ----------
  const searchModal = $("#searchModal");
  const searchInput = $("#searchInput");
  const searchResults = $("#searchResults");

  const searchItems = [
    ...DATA.agents.map((a) => ({
      title: `${a.name} (${a.coord})`,
      tag: a.category,
      keywords: `${a.name} ${a.shortName} ${a.coord} ${a.summary} ${a.packaging}`.toLowerCase(),
      action: () => selectAgent(a.id, true),
    })),
    { title: "Dynamic Architecture Flow", tag: "Core", keywords: "architecture control plane lifecycle", action: () => $("#architecture").scrollIntoView({ behavior: "smooth" }) },
    { title: "Why OS Sandbox vs Harness Default", tag: "Security", keywords: "sandbox bwrap seatbelt docker harness why", action: () => $("#why-sandbox").scrollIntoView({ behavior: "smooth" }) },
    { title: "Upstream Parity Benchmarks (nanolize & RBA)", tag: "Benchmarks", keywords: "benchmark parity nanolize rba researchboost speedup tomli", action: () => $("#benchmarks").scrollIntoView({ behavior: "smooth" }) },
    { title: "4 Native Harness Adapters", tag: "Harnesses", keywords: "claude codex dsh agy antigravity adapter", action: () => $("#harnesses").scrollIntoView({ behavior: "smooth" }) },
    { title: "1-Prompt Quickstart & CLI Reference", tag: "CLI", keywords: "quickstart cli install doctor freeze verify lineage", action: () => $("#quickstart").scrollIntoView({ behavior: "smooth" }) },
  ];

  function renderSearchHits(query) {
    const q = query.trim().toLowerCase();
    const hits = q ? searchItems.filter((it) => it.keywords.includes(q) || it.title.toLowerCase().includes(q)) : searchItems.slice(0, 8);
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
      : `<div style="padding:14px; color:var(--text-muted); font-size:13px;">No matching docs or agents.</div>`;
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
    }
  });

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
