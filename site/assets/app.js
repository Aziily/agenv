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
      title: "Step 1 — Conda-Style Package Install (agenv install <pkg>)",
      desc: "从标准包目录（agenv.toml + upstream.lock + install.sh）按 40 位 Git SHA 物化上游源码至 $AGENV_HOME/store/，在 $AGENV_HOME/envs/<pkg>/ 建好独立 .venv、CLI shims 与 env 级 [[mcp]]，宿主机零污染。",
      activeNode: 0,
      wireIdx: -1,
    },
    {
      title: "Step 2 — Ephemeral Worktree & BOOT*.md (agenv prepare / run)",
      desc: "为本次运行切出独立 git-worktree 或 ro-snapshot 与极简 BOOT-<role>.md，主会话只保留 <200 词薄入口，彻底隔离父上下文。",
      activeNode: 1,
      wireIdx: 0,
    },
    {
      title: "Step 3 — Native Subagent Dispatch (agenv-runner-ro / agenv-runner)",
      desc: "100% 复用 Claude Code / Codex / DSH / Antigravity 原生子代理与推理循环，按角色只读属性分派 agenv-runner-ro 或 agenv-runner，运行级 [[mcp]] 与随机回环桥 Token 严锁在 run_dir 内。",
      activeNode: 2,
      wireIdx: 1,
    },
    {
      title: "Step 4 — agenv freeze Locks Judge & Strips hidden_paths",
      desc: "跨阶段调用 agenv freeze 生成 SHA-256 哈希清单，并在临时 worktree 内物理剥离 hidden_paths（原仓库完好且不进 diff.patch），同时阻断 Shell 与原生 Read 工具越权窥探。",
      activeNode: 3,
      wireIdx: 2,
    },
    {
      title: "Step 5 — Host-Side Deterministic Verify (Anti-Tamper Gate)",
      desc: "agenv verify 先校验全部冻结文件 SHA-256（1 字节篡改即 FAIL_TAMPERED），再以零 LLM API Key 最小白名单环境独立运行 verify_command / 4-Gate A-B-A。",
      activeNode: 4,
      wireIdx: 3,
    },
    {
      title: "Step 6 — Fail-Closed Landing & Cleanup (agenv apply + finish)",
      desc: "仅当 verify PASS 且 diff.patch 严格在 run_dir 内无符号链接时，agenv apply [--branch] 安全合入主仓库；agenv finish --cleanup 彻底回收临时 worktree，零宿主机污染。",
      activeNode: 5,
      wireIdx: 4,
    },
  ];

  const ARCH_NODES = [
    { x: 24, y: 74, w: 138, h: 86, label: "agenv install", sub: "config + lock + env", accent: "#6366f1" },
    { x: 186, y: 74, w: 138, h: 86, label: "Worktree + BOOT", sub: "Ephemeral Isolation", accent: "#06b6d4" },
    { x: 348, y: 74, w: 138, h: 86, label: "Native Subagent", sub: "4 Harnesses · 0 Loop", accent: "#8b5cf6" },
    { x: 510, y: 74, w: 146, h: 86, label: "Worktree Guard", sub: "Native SB + Hide Strip", accent: "#f59e0b" },
    { x: 680, y: 74, w: 138, h: 86, label: "Frozen Verify", sub: "SHA-256 + 4-Gate", accent: "#10b981" },
    { x: 842, y: 74, w: 122, h: 86, label: "apply & clean", sub: "PASS Only · 0 Leak", accent: "#22d3ee" },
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
      const fill = isAct ? `${n.accent}26` : "var(--svg-node-bg)";
      const stroke = isAct ? n.accent : "var(--svg-node-stroke)";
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

  // ---------- 1b. Interactive 3-Pillar FLOW.md Shared-Worktree Simulator ----------
  const FLOW_SIM_NODES = [
    { id: "plan", x: 24, y: 38, w: 132, h: 74, tag: "AGENT", title: "brainstorm", sub: "plan · RO", color: "#3b82f6" },
    { id: "freeze", x: 180, y: 38, w: 132, h: 74, tag: "TOOL · GATE", title: "gate::freeze", sub: "tests/** SHA-256", color: "#f59e0b" },
    { id: "loop", x: 336, y: 38, w: 158, h: 74, tag: "TOOL · LOOP", title: "coder + debugger", sub: "max=5 · tests_failed", color: "#10b981" },
    { id: "verify_ag", x: 518, y: 38, w: 134, h: 74, tag: "AGENT", title: "verifier", sub: "verify · RO", color: "#3b82f6" },
    { id: "verify_gt", x: 676, y: 38, w: 136, h: 74, tag: "TOOL · GATE", title: "gate::verify", sub: "0 tamper + pytest", color: "#f59e0b" },
    { id: "apply", x: 836, y: 38, w: 128, h: 74, tag: "LANDING", title: "agenv apply", sub: "PASS → target", color: "#06b6d4" },
    { id: "hook_rba", x: 210, y: 174, w: 176, h: 74, tag: "WORKFLOW", title: "ResearchBoost", sub: "optimize · 4-Gate", color: "#8b5cf6" },
    { id: "hook_nano", x: 422, y: 174, w: 176, h: 74, tag: "WORKFLOW", title: "NVlabs/nanolize", sub: "simplify · env MCP", color: "#8b5cf6" },
    { id: "hook_dcr", x: 634, y: 174, w: 178, h: 74, tag: "WORKFLOW", title: "deep-code-review", sub: "verify · 3-role", color: "#8b5cf6" },
  ];

  const FLOW_SIM_SCENES = [
    {
      activeId: "plan",
      hookLit: false,
      rollback: false,
      diff: "+0",
      status: "PLANNING (RO)",
      ckpts: [{ id: "ckpt-0 (init)", state: "active" }],
      title: "1. [agent] plan::local::brainstorm::main — 只读规划",
      desc: "在共享隔离 worktree 上只读分析需求，产出变更方案；原仓库 target_repo 全程未触碰。",
    },
    {
      activeId: "freeze",
      hookLit: false,
      rollback: false,
      diff: "+0",
      status: "FROZEN (SHA-256)",
      ckpts: [
        { id: "ckpt-0", state: "active" },
        { id: "ckpt-1 (freeze)", state: "active" },
      ],
      title: "2. [tool] gate::freeze(tests/**) — 宿主机确定性锁定",
      desc: "零 LLM 参与：宿主机计算 tests/** 全部文件的 SHA-256 指纹并在只读/校验边界中锁定，杜绝后续改测试作弊。",
    },
    {
      activeId: "loop",
      hookLit: false,
      rollback: false,
      diff: "+142 / -18",
      status: "LOOP ITER 1/5",
      ckpts: [
        { id: "ckpt-0", state: "active" },
        { id: "ckpt-1", state: "active" },
        { id: "ckpt-2 (coder)", state: "active" },
      ],
      title: "3. [tool] loop (max=5, until: pytest passes) — coder + 条件 debugger",
      desc: "coder 在隔离 Worktree 内写入实现（+142 行），若测试失败自动触发 when: tests_failed 分支拉起 debugger 精准修复，并自动打 git checkpoint。",
    },
    {
      activeId: "hook_rba",
      hookLit: true,
      rollback: false,
      diff: "+142 → +118",
      status: "HOOK FIRED (RBA)",
      ckpts: [
        { id: "ckpt-0", state: "active" },
        { id: "ckpt-1", state: "active" },
        { id: "ckpt-2", state: "active" },
        { id: "ckpt-3 (rba)", state: "active" },
      ],
      title: "4a. [tool] hook (diff_lines >= 120) → [workflow] ResearchBoost",
      desc: "真实 git diff --numstat 检测到改动 ≥ 120 行，自动在当前共享 worktree 触发优化钩子：先由 ResearchBoost 做性能加速。",
    },
    {
      activeId: "hook_nano",
      hookLit: true,
      rollback: false,
      diff: "+118 → +64 (-46%)",
      status: "HOOK CHAIN (NANOLIZE)",
      ckpts: [
        { id: "ckpt-0", state: "active" },
        { id: "ckpt-1", state: "active" },
        { id: "ckpt-2", state: "active" },
        { id: "ckpt-3", state: "active" },
        { id: "ckpt-4 (nanolize)", state: "active" },
      ],
      title: "4b. 共享 Worktree 接力 → [workflow] nanolize → deep-code-review",
      desc: "紧接着在同一 worktree 交给 nanolize（使用其 env 私有 MCP，零主会话污染）精简多余抽象，再由 deep-code-review 独立审查。",
    },
    {
      activeId: "verify_gt",
      hookLit: false,
      rollback: false,
      diff: "+64 / -12",
      status: "VERIFY PASS",
      ckpts: [
        { id: "ckpt-0", state: "active" },
        { id: "ckpt-1", state: "active" },
        { id: "ckpt-2", state: "active" },
        { id: "ckpt-3", state: "active" },
        { id: "ckpt-4", state: "active" },
        { id: "ckpt-5 (verified)", state: "active" },
      ],
      title: "5. [agent] verifier → [tool] gate::verify — 双重认证 PASS",
      desc: "只读 verifier 独立复核 diff，宿主机 gate::verify 校验全部冻结测试 0 字节篡改并在零 API Key 白名单环境跑通 pytest。",
    },
    {
      activeId: "apply",
      hookLit: false,
      rollback: false,
      diff: "+64 / -12 (APPLIED)",
      status: "APPLIED CLEANLY",
      ckpts: [
        { id: "ckpt-0..5", state: "active" },
        { id: "diff.patch → target", state: "active" },
      ],
      title: "6. agenv apply <flow_run_id> --branch feat/verified-ship",
      desc: "仅对通过 verify PASS 的流运行允许合入：先 git apply --check --binary，再安全落盘到新分支并清理临时 worktree。",
    },
    {
      activeId: "verify_gt",
      hookLit: false,
      rollback: true,
      diff: "ROLLED BACK → ckpt-2",
      status: "FAIL_TAMPERED → ROLLBACK",
      ckpts: [
        { id: "ckpt-0", state: "active" },
        { id: "ckpt-1", state: "active" },
        { id: "ckpt-2 (restored)", state: "active" },
        { id: "bad-edit (reverted)", state: "rolled" },
      ],
      title: "⚠ 异常演练：[tool] gate::verify 检出 1 字节篡改 → 自动 Rollback",
      desc: "一旦发现受保护测试被篡改或验证失败，gate::verify 立即返回 FAIL_TAMPERED 并自动回滚到上一个安全 checkpoint，agenv apply 永久拒绝合入。",
    },
  ];

  let flowSimIdx = 0;
  let flowSimTimer = null;

  function renderFlowSim() {
    const host = $("#flowSimSvgHost");
    if (!host) return;
    const sc = FLOW_SIM_SCENES[flowSimIdx];
    const topIds = ["plan", "freeze", "loop", "verify_ag", "verify_gt", "apply"];
    const nodeById = Object.fromEntries(FLOW_SIM_NODES.map((n) => [n.id, n]));

    let wires = "";
    for (let i = 0; i < topIds.length - 1; i++) {
      const a = nodeById[topIds[i]];
      const b = nodeById[topIds[i + 1]];
      const x1 = a.x + a.w;
      const y1 = a.y + a.h / 2;
      const x2 = b.x;
      const y2 = b.y + b.h / 2;
      const lit = !sc.rollback && topIds.indexOf(sc.activeId) > i;
      wires += `<path class="flow-wire ${lit ? "animated" : ""}" d="M ${x1} ${y1} L ${x2} ${y2}" />`;
    }

    const loopN = nodeById.loop;
    const rbaN = nodeById.hook_rba;
    const nanoN = nodeById.hook_nano;
    const dcrN = nodeById.hook_dcr;
    const verN = nodeById.verify_ag;
    const hookCls = sc.hookLit ? "flow-wire animated" : "flow-wire mapping";
    wires += `
      <path class="${hookCls}" style="stroke:${sc.hookLit ? "#a855f7" : "var(--border-strong)"}"
        d="M ${loopN.x + loopN.w / 2} ${loopN.y + loopN.h} C ${loopN.x + loopN.w / 2} 148, ${rbaN.x + rbaN.w / 2} 142, ${rbaN.x + rbaN.w / 2} ${rbaN.y}" />
      <path class="${hookCls}" style="stroke:${sc.hookLit ? "#a855f7" : "var(--border-strong)"}"
        d="M ${rbaN.x + rbaN.w} ${rbaN.y + rbaN.h / 2} L ${nanoN.x} ${nanoN.y + nanoN.h / 2}" />
      <path class="${hookCls}" style="stroke:${sc.hookLit ? "#a855f7" : "var(--border-strong)"}"
        d="M ${nanoN.x + nanoN.w} ${nanoN.y + nanoN.h / 2} L ${dcrN.x} ${dcrN.y + dcrN.h / 2}" />
      <path class="${hookCls}" style="stroke:${sc.hookLit ? "#10b981" : "var(--border-strong)"}"
        d="M ${dcrN.x + dcrN.w / 2} ${dcrN.y} C ${dcrN.x + dcrN.w / 2} 142, ${verN.x + verN.w / 2} 148, ${verN.x + verN.w / 2} ${verN.y + verN.h}" />
      <rect x="298" y="128" width="390" height="24" rx="8" fill="var(--svg-bar-bg)" stroke="rgba(168,85,247,0.35)" />
      <text x="493" y="144" text-anchor="middle" fill="var(--svg-bar-text)" font-size="10.5" font-weight="700" font-family="monospace">
        [tool] hook (on: after_loop_iter, when: diff_lines &gt;= 120) — Shared Worktree
      </text>
    `;

    const nodesMarkup = FLOW_SIM_NODES.map((n) => {
      const isAct = n.id === sc.activeId;
      const accent = sc.rollback && isAct ? "#f43f5e" : n.color;
      const fill = isAct ? `${accent}26` : "var(--svg-node-bg)";
      const stroke = isAct ? accent : "var(--svg-node-stroke)";
      return `
        <g class="node-card ${isAct ? "active" : ""}" data-flow-node="${n.id}">
          <rect class="node-rect" x="${n.x}" y="${n.y}" width="${n.w}" height="${n.h}" fill="${fill}" stroke="${stroke}" />
          <rect x="${n.x}" y="${n.y}" width="${n.w}" height="4" rx="2" fill="${accent}" opacity="${isAct ? 1 : 0.45}" />
          <text x="${n.x + 10}" y="${n.y + 21}" fill="${accent}" font-size="9.5" font-weight="800" font-family="monospace">${n.tag}</text>
          <text x="${n.x + 10}" y="${n.y + 42}" fill="var(--text-strong)" font-size="12.5" font-weight="700">${n.title}</text>
          <text x="${n.x + 10}" y="${n.y + 60}" fill="var(--text-muted)" font-size="10.2" font-family="monospace">${n.sub}</text>
        </g>
      `;
    }).join("");

    host.innerHTML = `<svg viewBox="0 0 988 268" role="img" aria-label="3-pillar FLOW.md shared worktree simulator">${wires}${nodesMarkup}</svg>`;

    const normalSceneCount = FLOW_SIM_SCENES.length - 1;
    $("#flowSimTitle").textContent = sc.title;
    $("#flowSimDesc").textContent = sc.desc;
    $("#flowSimCounter").textContent =
      flowSimIdx === normalSceneCount ? "ROLLBACK" : `${flowSimIdx + 1} / ${normalSceneCount}`;
    $("#flowSimDiffPill").textContent = `diff_lines: ${sc.diff}`;
    const stPill = $("#flowSimStatusPill");
    stPill.textContent = sc.status;
    stPill.className = sc.rollback ? "pill-no mono" : "pill-yes mono";
    $("#flowSimCkpts").innerHTML =
      `<span class="mono" style="color:var(--text-muted);font-weight:700;">Checkpoints:</span>` +
      sc.ckpts.map((c) => `<span class="ckpt-pill ${c.state} mono">${c.id}</span>`).join("");

    const nodeSceneMap = { plan: 0, freeze: 1, loop: 2, hook_rba: 3, hook_nano: 4, hook_dcr: 4, verify_ag: 5, verify_gt: 5, apply: 6 };
    $$("[data-flow-node]", host).forEach((el) => {
      el.addEventListener("click", () => {
        stopFlowSimPlay();
        flowSimIdx = nodeSceneMap[el.dataset.flowNode] ?? 0;
        renderFlowSim();
      });
    });
  }

  function stopFlowSimPlay() {
    if (flowSimTimer) {
      clearInterval(flowSimTimer);
      flowSimTimer = null;
      const btn = $("#flowSimPlayBtn");
      if (btn) btn.textContent = "▶ Play Flow";
    }
  }

  if ($("#flowSimPlayBtn")) {
    $("#flowSimPlayBtn").addEventListener("click", () => {
      if (flowSimTimer) {
        stopFlowSimPlay();
        return;
      }
      const normalCount = FLOW_SIM_SCENES.length - 1;
      $("#flowSimPlayBtn").textContent = "⏸ Pause";
      flowSimTimer = setInterval(() => {
        flowSimIdx = (flowSimIdx + 1) % normalCount;
        renderFlowSim();
      }, 2100);
    });
    $("#flowSimNextBtn").addEventListener("click", () => {
      stopFlowSimPlay();
      flowSimIdx = (flowSimIdx + 1) % (FLOW_SIM_SCENES.length - 1);
      renderFlowSim();
    });
    $("#flowSimHookBtn").addEventListener("click", () => {
      stopFlowSimPlay();
      flowSimIdx = 3;
      renderFlowSim();
    });
    $("#flowSimRollbackBtn").addEventListener("click", () => {
      stopFlowSimPlay();
      flowSimIdx = FLOW_SIM_SCENES.length - 1;
      renderFlowSim();
    });
    $("#flowSimResetBtn").addEventListener("click", () => {
      stopFlowSimPlay();
      flowSimIdx = 0;
      renderFlowSim();
    });
    renderFlowSim();
  }

  // ---------- 2. Native Isolation Comparison Table ----------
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
          <span class="pill-yes">确定性宿主机保障</span>
          <div style="font-size:12.5px; color:var(--text); margin-top:6px;">${row.agenvNote}</div>
        </td>
      </tr>`
    )
    .join("");

  // ---------- 3. Dual-Layer Workflow Studio for ALL 12 Packages (11 Recipes + 1 Env Tool) ----------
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
      btn.addEventListener("click", () => {
        selectAgent(btn.dataset.selectAgent, true);
      });
    });
  }

  function renderAgentGrid() {
    const filtered = DATA.agents.filter((a) => {
      if (activeCategory === "ALL") return true;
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
        <rect x="32" y="138" width="924" height="28" rx="8" fill="var(--svg-bar-bg)" stroke="rgba(245,158,11,0.35)" />
        <text x="494" y="156" text-anchor="middle" fill="var(--svg-bar-text)" font-size="11" font-weight="700" font-family="monospace">
          agenv Control Plane Bridge: agenv.toml + upstream.lock  ⇄  Isolated env  ⇄  Native Harness Sandbox + Worktree  ⇄  SHA-256 Verify + apply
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

    const pkgDir = agent.kindGroup === "tool"
      ? `tools/${agent.shortName}`
      : (agent.parent ? `recipes/derivatives/${agent.shortName}` : `recipes/${agent.shortName}`);
    const scriptHint = agent.parent ? "" : `   # or: bash ${pkgDir}/install.sh`;
    const envCmd = agent.upstreamRepo
      ? `# 1. Conda-style isolated install (config + upstream.lock + .venv + shims + env [[mcp]])\n` +
        `agenv install ${agent.shortName}${scriptHint}\n` +
        `agenv env inspect ${agent.shortName} --json\n\n`
      : "";
    $("#studioCmdCode").textContent =
      envCmd +
      `# ${envCmd ? "2" : "1"}. Run isolated workflow & land verified patch (zero global pollution)\n` +
      `agenv playbook ${agent.coord}\n` +
      (agent.kindGroup === "tool"
        ? `agenv project init --target . -t ${pkgDir} && agenv sync --target . --json`
        : `agenv run ${agent.coord} --target . --task "Your goal"\n` +
          `agenv apply <run_id> --check && agenv apply <run_id> --branch feat/${agent.shortName}`);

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
    $$("[data-select-agent]", sidebarList).forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.selectAgent === id);
    });
    $$("[data-tile-agent]", agentGrid).forEach((btn) => {
      btn.classList.toggle("selected", btn.dataset.tileAgent === id);
    });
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
        <p style="font-size:12.5px; color:var(--text-muted); margin:0 0 8px;"><strong>原生沙盒与权限：</strong>${h.nativeSandbox}</p>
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
    { title: "Native Harness Sandbox + Worktree + SHA-256", tag: "Security", keywords: "sandbox worktree sha256 hidden harness native why", action: () => $("#why-sandbox").scrollIntoView({ behavior: "smooth" }) },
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
