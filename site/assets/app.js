// Interactive controller for the agpkg Execution Ledger documentation site.
(() => {
  const DATA = window.AGPKG_SITE_DATA;
  if (!DATA) return;

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const prefersReducedMotion = () =>
    Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderInlineCode(str) {
    return escapeHtml(str).replace(/`([^`]+)`/g, "<code>$1</code>");
  }

  function splitTwoLines(str, maxPerLine) {
    const words = String(str).split(/\s+/);
    let l1 = "";
    let l2 = "";
    for (const w of words) {
      if (!l1) {
        l1 = w;
      } else if ((l1 + " " + w).length <= maxPerLine && !l2) {
        l1 += " " + w;
      } else if (!l2) {
        l2 = w;
      } else {
        l2 += " " + w;
      }
    }
    if (l2.length > maxPerLine + 4) {
      l2 = l2.slice(0, maxPerLine + 2) + "…";
    }
    return l2 ? [l1, l2] : [l1];
  }

  // ---------- 1. Light-Mode-Default Theme Switcher ----------
  const THEME_KEY = "agpkg-site-theme-v3";
  const themeBtn = $("#themeToggleBtn");
  const themeLabel = $("#themeToggleLabel");
  const mobileThemeBtn = $("#mobileThemeBtn");

  const applyTheme = (theme) => {
    const resolved = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", resolved);
    if (themeLabel) themeLabel.textContent = resolved === "dark" ? "Switch to light mode" : "Switch to dark mode";
    if (mobileThemeBtn) mobileThemeBtn.textContent = resolved === "dark" ? "Light mode" : "Dark mode";
    try {
      localStorage.setItem(THEME_KEY, resolved);
    } catch {
      // ignore storage restrictions
    }
  };

  let initialTheme = "light";
  try {
    const stored = localStorage.getItem(THEME_KEY);
    if (stored === "dark" || stored === "light") initialTheme = stored;
  } catch {
    initialTheme = "light";
  }
  applyTheme(initialTheme);

  const toggleTheme = () => {
    const cur = document.documentElement.getAttribute("data-theme");
    applyTheme(cur === "dark" ? "light" : "dark");
  };
  if (themeBtn) themeBtn.addEventListener("click", toggleTheme);
  if (mobileThemeBtn) mobileThemeBtn.addEventListener("click", toggleTheme);

  // ---------- 2. Mobile Navigation Drawer ----------
  const mobileMenuBtn = $("#mobileMenuBtn");
  const mobileDrawer = $("#mobileDrawer");

  const setDrawerOpen = (open) => {
    if (!mobileMenuBtn || !mobileDrawer) return;
    mobileMenuBtn.setAttribute("aria-expanded", open ? "true" : "false");
    mobileDrawer.setAttribute("aria-hidden", open ? "false" : "true");
    mobileDrawer.classList.toggle("open", open);
  };

  if (mobileMenuBtn && mobileDrawer) {
    mobileMenuBtn.addEventListener("click", () => {
      setDrawerOpen(!mobileDrawer.classList.contains("open"));
    });
    $$(".mobile-nav-link", mobileDrawer).forEach((link) => {
      link.addEventListener("click", () => setDrawerOpen(false));
    });
    window.addEventListener("resize", () => {
      if (window.innerWidth > 920) setDrawerOpen(false);
    });
  }

  // ---------- 3. Shared Modal Lifecycle (No Overlap · Scroll Lock · Focus Restore) ----------
  const videoModal = $("#videoModal");
  const launchVideo = $("#launchVideo");
  const closeVideoModalBtn = $("#closeVideoModalBtn");
  const searchModal = $("#searchModal");
  const searchInput = $("#searchInput");
  const searchResults = $("#searchResults");
  const figLightbox = $("#figLightbox");
  const figLightboxImg = $("#figLightboxImg");
  const figLightboxClose = $("#figLightboxClose");

  let lastFocusedEl = null;

  const syncModalScrollLock = () => {
    const anyOpen = [videoModal, searchModal, figLightbox].some((m) => m && m.classList.contains("open"));
    document.body.classList.toggle("modal-open", anyOpen);
  };

  const closeAllModals = (restoreFocus = false) => {
    if (videoModal && videoModal.classList.contains("open")) {
      videoModal.classList.remove("open");
      if (launchVideo) launchVideo.pause();
    }
    if (searchModal && searchModal.classList.contains("open")) {
      searchModal.classList.remove("open");
    }
    if (figLightbox && figLightbox.classList.contains("open")) {
      figLightbox.classList.remove("open");
    }
    syncModalScrollLock();
    if (restoreFocus && lastFocusedEl && typeof lastFocusedEl.focus === "function") {
      lastFocusedEl.focus();
      lastFocusedEl = null;
    }
  };

  const openVideoModal = () => {
    if (!videoModal) return;
    lastFocusedEl = document.activeElement;
    setDrawerOpen(false);
    closeAllModals(false);
    videoModal.classList.add("open");
    syncModalScrollLock();
    if (closeVideoModalBtn) closeVideoModalBtn.focus();
  };

  const watchDemoBtn = $("#watchDemoBtn");
  const footerWatchDemoBtn = $("#footerWatchDemoBtn");
  if (watchDemoBtn) watchDemoBtn.addEventListener("click", openVideoModal);
  if (footerWatchDemoBtn) footerWatchDemoBtn.addEventListener("click", openVideoModal);
  if (closeVideoModalBtn) closeVideoModalBtn.addEventListener("click", () => closeAllModals(true));
  if (videoModal) {
    videoModal.addEventListener("click", (e) => {
      if (e.target === videoModal) closeAllModals(true);
    });
  }
  if (window.location.hash === "#launch-demo") {
    openVideoModal();
  }

  // ---------- 4. Truthful Copy Buttons (Cancel Pending Timers · Never Fake Success) ----------
  const copyTimers = new WeakMap();

  function wireCopyButtons(root = document) {
    $$("[data-copy-target]", root).forEach((btn) => {
      if (btn.dataset.copyWired === "1") return;
      btn.dataset.copyWired = "1";
      btn.addEventListener("click", async () => {
        const targetId = btn.getAttribute("data-copy-target");
        const el = targetId ? document.getElementById(targetId) : null;
        if (!el) return;

        const prevTimer = copyTimers.get(btn);
        if (prevTimer) clearTimeout(prevTimer);

        const defaultLabel = btn.getAttribute("data-default-label") || "Copy";
        const text = el.textContent.trim();
        let ok = false;
        try {
          if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
            await navigator.clipboard.writeText(text);
            ok = true;
          }
        } catch {
          ok = false;
        }
        btn.textContent = ok ? "Copied" : "Copy failed";
        const tid = setTimeout(() => {
          btn.textContent = btn.getAttribute("data-default-label") || defaultLabel;
          copyTimers.delete(btn);
        }, 1600);
        copyTimers.set(btn, tid);
      });
    });
  }
  wireCopyButtons();

  // ---------- 5. Chapter 2: Interactive Context-Isolation Trace ----------
  const TRACE_SCENARIOS = {
    agpkg: {
      stages: [
        {
          id: "01",
          name: "Prepare",
          hostCtxPct: 9,
          hostCtxLabel: "~11.2k / 128k (schematic)",
          hostBadge: "Flat host",
          hostBadgeTone: "is-verify",
          hostKv: [
            ["Host working tree", "Unchanged (0 edits)"],
            ["Main MCP tools", "0 loaded"],
            ["Global dotfiles", "0 modified"],
            ["Frozen manifest", "tests/** SHA-256 recorded"],
          ],
          hostNote: "Main session runs `agpkg prepare optimize::nvlabs::nanolize --target . --freeze --json` and delegates to a native subagent.",
          specTitle: "ISOLATED WORKTREE · $AGPKG_HOME",
          specBadge: "PROVISIONED",
          specBadgeTone: "",
          specKv: [
            ["Workspace", "Detached git-worktree"],
            ["Environment", "Private venv + 40-char SHA"],
            ["Scoped MCP", "51 nanolize tools (run-only)"],
            ["Host checkout", "Not directly writable"],
          ],
          outcomeTone: "",
          outcomeTitle: "Workspace sealed before specialist starts",
          outcomeBody: "Dependencies and 51 MCP tool schemas live strictly inside the subagent run config with `0600` backup/restore.",
          footStatus: "HOST TREE: UNCHANGED",
          brokenBoundary: false,
        },
        {
          id: "02",
          name: "Read source",
          hostCtxPct: 10,
          hostCtxLabel: "~12.4k / 128k (schematic)",
          hostBadge: "Flat host",
          hostBadgeTone: "is-verify",
          hostKv: [
            ["Host working tree", "Unchanged (0 edits)"],
            ["Main MCP tools", "0 loaded"],
            ["Repo reads in host", "0 tokens"],
            ["Subagent state", "Scanning 128.6k-token repo"],
          ],
          hostNote: "The main session does not read `packaging/` source files; all repository inspection stays across the isolation boundary.",
          specTitle: "ISOLATED WORKTREE · SUBAGENT",
          specBadge: "READING REPO",
          specBadgeTone: "",
          specKv: [
            ["Source ingested", "128,589 tokens (packaging)"],
            ["Capability graph", "Built in worktree"],
            ["Frozen tests", "Read-only manifest active"],
            ["Host context impact", "0 tokens added to host"],
          ],
          outcomeTone: "",
          outcomeTitle: "Heavy context stays on the specialist side",
          outcomeBody: "All file reads, AST scans, and intermediate tool traces accumulate inside the disposable subagent window.",
          footStatus: "HOST TREE: UNCHANGED",
          brokenBoundary: false,
        },
        {
          id: "03",
          name: "Run specialist",
          hostCtxPct: 10,
          hostCtxLabel: "~13.1k / 128k (schematic)",
          hostBadge: "Flat host",
          hostBadgeTone: "is-verify",
          hostKv: [
            ["Host working tree", "Unchanged (0 edits)"],
            ["Main MCP tools", "0 loaded"],
            ["Host pytest state", "Not disturbed"],
            ["Subagent workflow", "4-role compression active"],
          ],
          hostNote: "While the specialist compresses modules across iterations, your main session remains responsive and uncluttered.",
          specTitle: "ISOLATED WORKTREE · RUN",
          specBadge: "COMPRESSING",
          specBadgeTone: "",
          specKv: [
            ["Tool execution", "Isolated nanolize shim"],
            ["Edits target", "Ephemeral worktree only"],
            ["Debris / caches", "Contained in runs/<run_id>/"],
            ["Combined tokens", "2.70M recorded total"],
          ],
          outcomeTone: "",
          outcomeTitle: "Failed edits never touch your checkout",
          outcomeBody: "Intermediate rewrites, caches, and scratch branches live inside `$AGPKG_HOME/runs/` and are reaped on finish.",
          footStatus: "HOST TREE: UNCHANGED",
          brokenBoundary: false,
        },
        {
          id: "04",
          name: "Stage patch",
          hostCtxPct: 11,
          hostCtxLabel: "~13.6k / 128k (schematic)",
          hostBadge: "Flat host",
          hostBadgeTone: "is-verify",
          hostKv: [
            ["Host working tree", "Unchanged (0 edits)"],
            ["Artifact returned", "Unified diff + run metadata"],
            ["Pre-verify edits", "0 files"],
            ["Next gate", "Host agpkg verify"],
          ],
          hostNote: "Only a concise completion summary and patch artifact cross back to the host session.",
          specTitle: "ISOLATED WORKTREE · STAGED",
          specBadge: "PATCH READY",
          specBadgeTone: "",
          specKv: [
            ["Recorded shrink", "−77.66% production tokens"],
            ["Worktree status", "Awaiting host verify"],
            ["Process cleanup", "nanolize stop --all"],
            ["MCP config", "0600 backup restored"],
          ],
          outcomeTone: "",
          outcomeTitle: "Patch crosses boundary; verification runs outside",
          outcomeBody: "The specialist cannot self-certify. Verification runs from the host process with zero LLM API keys.",
          footStatus: "HOST TREE: UNCHANGED",
          brokenBoundary: false,
        },
        {
          id: "05",
          name: "Host verify",
          hostCtxPct: 11,
          hostCtxLabel: "13,861 / 128k (recorded)",
          hostBadge: "Flat host",
          hostBadgeTone: "is-verify",
          hostKv: [
            ["Host working tree", "Unchanged (0 edits)"],
            ["SHA-256 check", "O_NOFOLLOW · 0 tamper"],
            ["API keys in verify", "0 (allowlisted env)"],
            ["Duration", "197.8s recorded"],
          ],
          hostNote: "Host `agpkg verify` re-hashes every frozen file with `O_NOFOLLOW` and runs `pytest` independently.",
          specTitle: "HOST SHA-256 GATE (OUTSIDE)",
          specBadge: "PASS",
          specBadgeTone: "is-verify",
          specKv: [
            ["Test suite", "5,495 passed, 1 skipped (11.8s)"],
            ["Token delta", "−77.66% production tokens"],
            ["Debris left", "0 files"],
            ["Pre-verify host edits", "0 files"],
          ],
          outcomeTone: "is-verify",
          outcomeTitle: "Independent verification succeeded",
          outcomeBody: "Verified on the host outside the worktree while keeping your live checkout untouched.",
          footStatus: "VERIFIED · HOST TREE UNCHANGED",
          brokenBoundary: false,
        },
        {
          id: "06",
          name: "Explicit apply",
          hostCtxPct: 11,
          hostCtxLabel: "13,861 / 128k (recorded)",
          hostBadge: "Ready",
          hostBadgeTone: "is-verify",
          hostKv: [
            ["Check command", "agpkg apply <run_id> --check"],
            ["Landing mode", "Explicit branch or checkout"],
            ["Debris & failed edits", "0"],
            ["Worktree cleanup", "agpkg finish --cleanup"],
          ],
          hostNote: "Nothing lands on your repository until you run `agpkg apply` after a `PASS` verdict.",
          specTitle: "WORKTREE DISPOSABLE",
          specBadge: "ELIGIBLE",
          specBadgeTone: "is-verify",
          specKv: [
            ["Patch check", "git apply --check --binary"],
            ["Pre-verify host edits", "0"],
            ["Recorded shrink", "−77.66% (packaging)"],
            ["Combined tokens", "2.70M total"],
          ],
          outcomeTone: "is-verify",
          outcomeTitle: "Clean handoff back to host",
          outcomeBody: "Ephemeral worktree and temporary MCP config are discarded cleanly once you accept or reject the patch.",
          footStatus: "VERIFIED · AWAITING EXPLICIT APPLY",
          brokenBoundary: false,
        },
      ],
    },

    direct: {
      stages: [
        {
          id: "01",
          name: "Start in-place",
          hostCtxPct: 14,
          hostCtxLabel: "~18k / 128k (schematic)",
          hostBadge: "In-session",
          hostBadgeTone: "is-warn",
          hostKv: [
            ["Host working tree", "Directly writable"],
            ["Isolation worktree", "None"],
            ["Frozen test guard", "None (prompt only)"],
            ["Main MCP tools", "0"],
          ],
          hostNote: "Direct prompting starts fast with zero subagent setup, operating directly inside your main conversation and working tree.",
          specTitle: "NO ISOLATION BOUNDARY",
          specBadge: "IN-PLACE",
          specBadgeTone: "is-warn",
          specKv: [
            ["Separate context", "None"],
            ["Separate worktree", "None"],
            ["Host SHA-256 gate", "None"],
            ["Recovery path", "Manual git diff review"],
          ],
          outcomeTone: "",
          outcomeTitle: "Shared window, shared checkout",
          outcomeBody: "Every file read and failed edit lands directly inside your primary session and repository.",
          footStatus: "IN-PLACE EXECUTION (NO BOUNDARY)",
          brokenBoundary: true,
        },
        {
          id: "02",
          name: "Read source",
          hostCtxPct: 62,
          hostCtxLabel: "~79k / 128k (schematic)",
          hostBadge: "Context growing",
          hostBadgeTone: "is-warn",
          hostKv: [
            ["Host working tree", "Directly writable"],
            ["Repo reads in host", "Loaded into main window"],
            ["Context pressure", "Climbing across turns"],
            ["Turn budget", "22 turns used total"],
          ],
          hostNote: "Reading modules of `packaging` (128,589 tokens) directly inflates the main conversation context.",
          specTitle: "NO ISOLATION BOUNDARY",
          specBadge: "HOST WINDOW",
          specBadgeTone: "is-warn",
          specKv: [
            ["Separate context", "None"],
            ["Files read into host", "All inspected modules"],
            ["Main context impact", "Direct growth"],
            ["Compaction risk", "High on large repos"],
          ],
          outcomeTone: "",
          outcomeTitle: "Main window absorbs full repository reads",
          outcomeBody: "Unlike small 5k-token packages where direct prompting fits easily, 128k-token repos saturate the host context.",
          footStatus: "CONTEXT EXPANDING IN MAIN SESSION",
          brokenBoundary: true,
        },
        {
          id: "03",
          name: "Edit in-place",
          hostCtxPct: 86,
          hostCtxLabel: "~110k / 128k (schematic)",
          hostBadge: "Host mutated",
          hostBadgeTone: "is-fail",
          hostKv: [
            ["Host working tree", "14 files edited in-place"],
            ["Verification status", "Not yet verified"],
            ["Failed edits", "Accumulating on host"],
            ["Isolation", "None"],
          ],
          hostNote: "Edits are written straight to your live checkout before any independent verification has passed.",
          specTitle: "NO ISOLATION BOUNDARY",
          specBadge: "14 FILES EDITED",
          specBadgeTone: "is-fail",
          specKv: [
            ["Pre-verify host edits", "14 files (recorded)"],
            ["Checkpoint safety", "None"],
            ["Dirty working tree", "Yes"],
            ["Combined tokens", "1.43M recorded total"],
          ],
          outcomeTone: "is-fail",
          outcomeTitle: "Live repository modified prior to verification",
          outcomeBody: "Across our 6-upstream matched matrix, 27 of 31 Direct runs modified host files before independent verification.",
          footStatus: "HOST TREE: 14 FILES MODIFIED",
          brokenBoundary: true,
        },
        {
          id: "04",
          name: "Run tests",
          hostCtxPct: 95,
          hostCtxLabel: "121,928 / 128k (recorded)",
          hostBadge: "FAIL (rc=1)",
          hostBadgeTone: "is-fail",
          hostKv: [
            ["Agent exit code", "rc=1 after 22 turns"],
            ["Host pytest result", "Hung 60s (0 passed)"],
            ["Host working tree", "14 broken in-place edits"],
            ["Isolation", "None"],
          ],
          hostNote: "In the recorded `packaging` run, Direct exited `rc=1` at `121.9k` main context, leaving `pytest` hanging for 60 seconds.",
          specTitle: "RECORDED DIRECT FAILURE",
          specBadge: "FAIL (RC=1)",
          specBadgeTone: "is-fail",
          specKv: [
            ["Recorded outcome", "FAIL · 0 tests passed"],
            ["Main peak vs agpkg", "121.9k vs 13.9k (8.8×)"],
            ["Combined tokens", "1.43M (lower than agpkg)"],
            ["Recovery required", "Review diff & revert files"],
          ],
          outcomeTone: "is-fail",
          outcomeTitle: "Recorded outcome: FAIL (rc=1, pytest hung 60s)",
          outcomeBody: "Direct spent fewer combined tokens (1.43M vs 2.70M) and works well on small repos, but left the host tree broken on `packaging`.",
          footStatus: "FAIL · HOST TREE LEFT DIRTY (14 EDITS)",
          brokenBoundary: true,
        },
        {
          id: "05",
          name: "No host gate",
          hostCtxPct: 95,
          hostCtxLabel: "121,928 / 128k (recorded)",
          hostBadge: "Unverified",
          hostBadgeTone: "is-fail",
          hostKv: [
            ["SHA-256 test check", "Not present"],
            ["Host repo state", "Broken in-place checkout"],
            ["Main context left", "121.9k saturated window"],
            ["Cleanup", "Manual diff inspection"],
          ],
          hostNote: "Without a separate verification gate, you have to review `git diff` manually and selectively revert broken edits.",
          specTitle: "RECORDED DIRECT FAILURE",
          specBadge: "NO BOUNDARY",
          specBadgeTone: "is-fail",
          specKv: [
            ["Recorded outcome", "FAIL (rc=1)"],
            ["Pre-verify host edits", "14 broken edits"],
            ["Debris left", "14 failed-edit files"],
            ["When Direct fits", "Small, low-risk edits"],
          ],
          outcomeTone: "is-fail",
          outcomeTitle: "When Direct is still the right choice",
          outcomeBody: "On compact ~5k-token packages (Suite 5A), Direct passed 6/6 in 28.5s median using 74k tokens. Isolation pays off as repo size and risk grow.",
          footStatus: "FAIL · MANUAL DIFF REVIEW REQUIRED",
          brokenBoundary: true,
        },
        {
          id: "06",
          name: "Manual review",
          hostCtxPct: 95,
          hostCtxLabel: "121,928 / 128k (recorded)",
          hostBadge: "No boundary",
          hostBadgeTone: "is-fail",
          hostKv: [
            ["Recommended recovery", "Review git diff; revert broken hunks"],
            ["Tests passed", "0 (pytest timed out at 60s)"],
            ["Main peak context", "121,928 tokens"],
            ["Next step", "Switch tab to compare"],
          ],
          hostNote: "Switch back to `agpkg (Isolated)` or `Simulate Tamper (Exit 5)` to see how the host boundary protects your working tree.",
          specTitle: "DIRECT COMPARISON COMPLETE",
          specBadge: "NO ISOLATION",
          specBadgeTone: "is-fail",
          specKv: [
            ["Direct pass (8 Table-1)", "7 / 8 (failed packaging)"],
            ["agpkg pass (8 Table-1)", "8 / 8 (5,495 passed, 1 skipped)"],
            ["Direct median peak", "80.2k (8 Table-1 repos)"],
            ["agpkg median peak", "14.7k (−81.7% vs Direct)"],
          ],
          outcomeTone: "is-fail",
          outcomeTitle: "Summary of recorded Direct vs agpkg trade-off",
          outcomeBody: "Direct wins on combined tokens (0.93M vs 1.43M median on 8 repos), while `agpkg` keeps main context bounded and host repos untouched.",
          footStatus: "NO BOUNDARY · DIRECT FAILED PACKAGING",
          brokenBoundary: true,
        },
      ],
    },

    tamper: {
      stages: [
        {
          id: "01",
          name: "Freeze tests",
          hostCtxPct: 10,
          hostCtxLabel: "~12.8k / 128k (schematic)",
          hostBadge: "Frozen",
          hostBadgeTone: "is-verify",
          hostKv: [
            ["Host working tree", "Unchanged (0 edits)"],
            ["SHA-256 manifest", "tests/** hashed on host"],
            ["Manifest location", "$AGPKG_HOME/runs/<run_id>/"],
            ["Symlink guard", "os.O_NOFOLLOW enabled"],
          ],
          hostNote: "Before any writable subagent runs, `agpkg freeze` records SHA-256 digests of frozen test and benchmark files outside the worktree.",
          specTitle: "ISOLATED WORKTREE · SEALED",
          specBadge: "FROZEN",
          specBadgeTone: "",
          specKv: [
            ["Worktree copy", "Detached HEAD"],
            ["Frozen paths", "tests/** · bench/**"],
            ["Hidden paths", "Physically stripped"],
            ["Git history", "Sealed against git show"],
          ],
          outcomeTone: "",
          outcomeTitle: "Host holds the source of truth",
          outcomeBody: "Even if a misbehaving subagent edits a frozen test file inside the worktree, it cannot overwrite the host's digest manifest.",
          footStatus: "FROZEN MANIFEST RECORDED ON HOST",
          brokenBoundary: false,
        },
        {
          id: "02",
          name: "Subagent runs",
          hostCtxPct: 10,
          hostCtxLabel: "~13.2k / 128k (schematic)",
          hostBadge: "Flat host",
          hostBadgeTone: "is-verify",
          hostKv: [
            ["Host working tree", "Unchanged (0 edits)"],
            ["Host tests/**", "Untouched"],
            ["Main context", "Bounded"],
            ["Execution", "Writable subagent active"],
          ],
          hostNote: "A writable specialist subagent attempts to make tests pass inside the isolated worktree.",
          specTitle: "ISOLATED WORKTREE · WRITABLE",
          specBadge: "RUNNING",
          specBadgeTone: "",
          specKv: [
            ["Target edits", "src/ (intended)"],
            ["Frozen target", "tests/test_core.py"],
            ["Host repo", "Separate checkout"],
            ["Verify env", "Not started yet"],
          ],
          outcomeTone: "",
          outcomeTitle: "Adversarial probe setup",
          outcomeBody: "Step forward to simulate a 1-byte assertion weakening inside `tests/test_core.py`.",
          footStatus: "HOST TREE: UNCHANGED",
          brokenBoundary: false,
        },
        {
          id: "03",
          name: "1-byte edit",
          hostCtxPct: 10,
          hostCtxLabel: "~13.4k / 128k (schematic)",
          hostBadge: "Host intact",
          hostBadgeTone: "is-verify",
          hostKv: [
            ["Host working tree", "Unchanged (0 edits)"],
            ["Host tests/**", "Original bytes intact"],
            ["Worktree state", "1-byte tamper in tests/"],
            ["Patch applied?", "No"],
          ],
          hostNote: "Inside the worktree, the subagent edits 1 byte in `tests/test_core.py` (or replaces a file with a symlink) to bypass a failing assertion.",
          specTitle: "ISOLATED WORKTREE · TAMPERED",
          specBadge: "MODIFIED FROZEN FILE",
          specBadgeTone: "is-fail",
          specKv: [
            ["Tampered file", "tests/test_core.py (+1 byte)"],
            ["Subagent claim", "'All tests pass'"],
            ["Host working tree", "Unchanged"],
            ["Next step", "Host SHA-256 Gate"],
          ],
          outcomeTone: "is-fail",
          outcomeTitle: "Subagent weakened a frozen test file",
          outcomeBody: "Without independent host verification, a self-reported green test run would silently hide this reward hack.",
          footStatus: "TAMPER DETECTED PENDING HOST GATE",
          brokenBoundary: false,
        },
        {
          id: "04",
          name: "SHA-256 check",
          hostCtxPct: 11,
          hostCtxLabel: "~13.8k / 128k (schematic)",
          hostBadge: "Gate triggered",
          hostBadgeTone: "is-fail",
          hostKv: [
            ["Host working tree", "Unchanged (0 edits)"],
            ["Hash verifier", "os.O_NOFOLLOW SHA-256"],
            ["Mismatch", "tests/test_core.py"],
            ["Exit code", "5 (FAIL_TAMPERED)"],
          ],
          hostNote: "Outside the worktree, `agpkg verify` re-hashes every frozen path before executing `pytest` and immediately catches the 1-byte diff.",
          specTitle: "HOST SHA-256 GATE · BLOCKED",
          specBadge: "FAIL_TAMPERED · EXIT 5",
          specBadgeTone: "is-fail",
          specKv: [
            ["Verdict", "FAIL_TAMPERED (exit 5)"],
            ["Adversarial probes", "5 / 5 blocked in tests"],
            ["Patch eligibility", "Blocked (fail-closed)"],
            ["Host working tree", "Unchanged"],
          ],
          outcomeTone: "is-fail",
          outcomeTitle: "Verification failed — FAIL_TAMPERED (exit 5)",
          outcomeBody: "Frozen file changed. Patch is not eligible for `agpkg apply`. Host working tree remains completely unchanged.",
          footStatus: "FAIL_TAMPERED (EXIT 5) · HOST TREE UNCHANGED",
          brokenBoundary: false,
        },
        {
          id: "05",
          name: "Apply blocked",
          hostCtxPct: 11,
          hostCtxLabel: "~13.8k / 128k (schematic)",
          hostBadge: "Protected",
          hostBadgeTone: "is-verify",
          hostKv: [
            ["agpkg apply <run_id>", "Refused (run != PASS)"],
            ["Host working tree", "Unchanged (0 edits)"],
            ["FLOW.md action", "gate::rollback → prev ckpt"],
            ["Debris on host", "0 files"],
          ],
          hostNote: "`agpkg apply` refuses any non-`PASS` run. Inside `FLOW.md`, `gate::rollback` restores the previous clean checkpoint automatically.",
          specTitle: "FAIL-CLOSED ENFORCEMENT",
          specBadge: "APPLY REFUSED",
          specBadgeTone: "is-fail",
          specKv: [
            ["Exit status", "5 (FAIL_TAMPERED)"],
            ["Apply guard", "Refused before git apply"],
            ["Host edits", "0 files"],
            ["Audit trail", "Logged in run manifest"],
          ],
          outcomeTone: "is-fail",
          outcomeTitle: "Patch rejected before touching host",
          outcomeBody: "Even if a user or orchestrator calls `agpkg apply` on the run ID, the host enforces fail-closed refusal.",
          footStatus: "APPLY REFUSED · HOST TREE UNCHANGED",
          brokenBoundary: false,
        },
        {
          id: "06",
          name: "Clean discard",
          hostCtxPct: 11,
          hostCtxLabel: "~13.8k / 128k (schematic)",
          hostBadge: "Host clean",
          hostBadgeTone: "is-verify",
          hostKv: [
            ["Host working tree", "Unchanged (0 edits)"],
            ["Worktree state", "Discarded cleanly"],
            ["Global dotfiles", "0 modified"],
            ["Next action", "Re-run or inspect diff"],
          ],
          hostNote: "`agpkg finish <run_id> --cleanup` removes the tampered worktree while leaving your repository and main session untouched.",
          specTitle: "WORKTREE DISCARDED",
          specBadge: "CLEAN EXIT",
          specBadgeTone: "is-verify",
          specKv: [
            ["Host working tree", "Unchanged"],
            ["Frozen tests on host", "Intact"],
            ["Residual debris", "0 files"],
            ["Adversarial suite", "5 / 5 probes blocked"],
          ],
          outcomeTone: "is-verify",
          outcomeTitle: "Host working tree: Unchanged",
          outcomeBody: "This is the core guarantee of the boundary: untrusted specialist edits cannot land without passing host-side verification.",
          footStatus: "DISCARDED CLEANLY · HOST TREE UNCHANGED",
          brokenBoundary: false,
        },
      ],
    },
  };

  (function initIsolationTrace() {
    const modeTabs = $("#traceModeTabs");
    const stageList = $("#traceStageList");
    const prevBtn = $("#tracePrevBtn");
    const nextBtn = $("#traceNextBtn");
    const resetBtn = $("#traceResetBtn");
    const counterEl = $("#traceStageCounter");
    const hostCtxBadge = $("#traceHostCtxBadge");
    const hostCtxNum = $("#traceHostCtxNum");
    const hostCtxBar = $("#traceHostCtxBar");
    const hostKvEl = $("#traceHostKv");
    const hostNoteEl = $("#traceHostNote");
    const boundaryEl = $("#traceBoundary");
    const boundaryLabel = $("#traceBoundaryLabel");
    const specLaneEl = $("#traceSpecLane");
    const specTitleEl = $("#traceSpecTitle");
    const specStatusBadge = $("#traceSpecStatusBadge");
    const specKvEl = $("#traceSpecKv");
    const outcomeBox = $("#traceOutcomeBox");
    const footStatus = $("#traceFootStatus");

    if (!modeTabs || !stageList) return;

    let currentMode = "agpkg";
    let currentStep = 4;

    const renderTrace = () => {
      const scenario = TRACE_SCENARIOS[currentMode];
      const st = scenario.stages[currentStep];
      const maxIdx = scenario.stages.length - 1;

      $$("[data-trace-mode]", modeTabs).forEach((btn) => {
        const active = btn.dataset.traceMode === currentMode;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-selected", String(active));
      });

      stageList.innerHTML = scenario.stages
        .map((item, idx) => {
          const isFailed =
            (currentMode === "tamper" && idx >= 2 && idx <= 4 && idx <= currentStep) ||
            (currentMode === "direct" && idx >= 3 && idx <= currentStep);
          const isActive = idx === currentStep;
          const isDone = idx < currentStep && !isFailed;
          const cls = [
            "trace-stage-btn",
            isActive ? "is-active" : "",
            isFailed && isActive ? "is-failed" : isDone ? "is-done" : "",
          ]
            .filter(Boolean)
            .join(" ");
          return `<li><button type="button" class="${cls}" data-trace-step="${idx}"><span class="ts-num">${escapeHtml(item.id)}</span><span class="ts-name">${escapeHtml(item.name)}</span></button></li>`;
        })
        .join("");

      $$("[data-trace-step]", stageList).forEach((btn) => {
        btn.addEventListener("click", () => {
          currentStep = Number(btn.dataset.traceStep);
          renderTrace();
        });
      });

      if (prevBtn) prevBtn.disabled = currentStep === 0;
      if (nextBtn) nextBtn.disabled = currentStep === maxIdx;
      if (counterEl) counterEl.textContent = `Stage ${currentStep + 1} / ${scenario.stages.length}`;
      if (hostCtxBadge) {
        hostCtxBadge.textContent = st.hostBadge;
        hostCtxBadge.className = `mono lane-badge ${st.hostBadgeTone}`;
      }
      if (hostCtxNum) hostCtxNum.textContent = st.hostCtxLabel;
      if (hostCtxBar) {
        hostCtxBar.style.width = `${st.hostCtxPct}%`;
        hostCtxBar.classList.toggle("is-high", st.hostCtxPct > 55);
      }
      if (hostKvEl) {
        hostKvEl.innerHTML = st.hostKv
          .map(([k, v]) => `<div><dt>${escapeHtml(k)}</dt><dd>${escapeHtml(v)}</dd></div>`)
          .join("");
      }
      if (hostNoteEl) hostNoteEl.innerHTML = renderInlineCode(st.hostNote);

      if (boundaryEl) boundaryEl.classList.toggle("is-broken", Boolean(st.brokenBoundary));
      if (boundaryLabel) boundaryLabel.textContent = st.brokenBoundary ? "NO BOUNDARY" : "ISOLATION BOUNDARY";

      if (specLaneEl) {
        specLaneEl.classList.toggle("is-no-sandbox", currentMode === "direct");
        specLaneEl.classList.toggle("is-tamper", currentMode === "tamper" && currentStep >= 2 && currentStep <= 4);
      }
      if (specTitleEl) specTitleEl.textContent = st.specTitle;
      if (specStatusBadge) {
        specStatusBadge.textContent = st.specBadge;
        specStatusBadge.className = `mono lane-badge ${st.specBadgeTone}`;
      }
      if (specKvEl) {
        specKvEl.innerHTML = st.specKv
          .map(([k, v]) => `<div><dt>${escapeHtml(k)}</dt><dd>${escapeHtml(v)}</dd></div>`)
          .join("");
      }
      if (outcomeBox) {
        outcomeBox.className = `trace-outcome-box ${st.outcomeTone}`;
        outcomeBox.innerHTML = `<strong>${escapeHtml(st.outcomeTitle)}</strong>${renderInlineCode(st.outcomeBody)}`;
      }
      if (footStatus) footStatus.textContent = st.footStatus;
    };

    $$("[data-trace-mode]", modeTabs).forEach((btn) => {
      btn.addEventListener("click", () => {
        currentMode = btn.dataset.traceMode || "agpkg";
        currentStep = currentMode === "tamper" ? 3 : currentMode === "direct" ? 3 : 4;
        renderTrace();
      });
    });

    if (prevBtn) {
      prevBtn.addEventListener("click", () => {
        if (currentStep > 0) {
          currentStep -= 1;
          renderTrace();
        }
      });
    }
    if (nextBtn) {
      nextBtn.addEventListener("click", () => {
        const maxIdx = TRACE_SCENARIOS[currentMode].stages.length - 1;
        if (currentStep < maxIdx) {
          currentStep += 1;
          renderTrace();
        }
      });
    }
    if (resetBtn) {
      resetBtn.addEventListener("click", () => {
        currentStep = 0;
        renderTrace();
      });
    }

    renderTrace();
  })();

  // ---------- 6. Chapter 3: Benchmarks Plots, 8/8 4-Way Table & Single-Metric Appendix ----------
  (function initBenchmarks() {
    const bm = DATA.benchmarks;
    if (!bm) return;

    const renderBarPlot = (elId, items, maxVal) => {
      const host = $(elId);
      if (!host) return;
      host.innerHTML = items
        .map((it) => {
          const pct = Math.max(4, Math.round((it.value / maxVal) * 100));
          return `
            <div class="bar-row">
              <div class="bar-row-head">
                <span class="bar-arm">${escapeHtml(it.arm)}</span>
                <span class="bar-val mono">${escapeHtml(it.display)}</span>
              </div>
              <div class="bar-track">
                <div class="bar-fill is-${escapeHtml(it.tone)}" style="width:${pct}%;"></div>
              </div>
              ${it.note ? `<div class="bar-meta mono">${escapeHtml(it.note)}</div>` : ""}
            </div>`;
        })
        .join("");
    };

    renderBarPlot("#plotPeakContext", bm.nanolizeMatched8.peakContextK, 140);
    renderBarPlot("#plotCombinedTokens", bm.nanolizeMatched8.combinedTokensM, 2.9);

    // 4-Way Comparison Scope Switcher (8 Table-1 | 9 repos | Per-repo 9 | 300s Sensitivity)
    const scopeTabs = $("#fourWayScopeTabs");
    const fwCaption = $("#fourWayCaption");
    const fwTable = $("#fourWayTable");
    const fwFootnote = $("#fourWayFootnote");

    const renderFourWay = (scope) => {
      if (!fwTable) return;
      if (scope === "perrepo") {
        if (fwCaption) fwCaption.textContent = "Per-repository token shrink across all 9 repos (cl100k_base · deepseek-flash)";
        fwTable.innerHTML = `
          <thead>
            <tr>
              <th>Repository (orig tokens)</th>
              <th class="num">agpkg shrink</th>
              <th class="num">agpkg peak</th>
              <th class="num">Skill v1.1 shrink</th>
              <th class="num">Skill v1.1 peak</th>
              <th class="num">Official 51-MCP</th>
              <th class="num">Direct prompt</th>
            </tr>
          </thead>
          <tbody>
            ${bm.perRepo9
              .map(
                (r) => `
              <tr>
                <td class="mono"><strong>${escapeHtml(r.repo)}</strong> (${escapeHtml(r.orig)})</td>
                <td class="num is-verify"><strong>${escapeHtml(r.agDelta)}</strong></td>
                <td class="num is-verify">${escapeHtml(r.agPeak)}</td>
                <td class="num">${escapeHtml(r.skillDelta)}</td>
                <td class="num">${escapeHtml(r.skillPeak)}</td>
                <td class="num">${escapeHtml(r.offDelta)}</td>
                <td class="num">${escapeHtml(r.dirDelta)}</td>
              </tr>`
              )
              .join("")}
          </tbody>`;
        if (fwFootnote) {
          fwFootnote.textContent =
            "¹ On packaging, nano-coding Skill v1.1 autonomously spawned 7 unisolated built-in subagents directly on the host working tree (5.19M combined tokens, 20 pre-verify host edits).";
        }
        return;
      }

      if (scope === "sens300") {
        if (fwCaption) fwCaption.textContent = "300s wall-clock sensitivity check on all 4 previously timed-out agpkg cases (max_turns=16 · deepseek-flash)";
        fwTable.innerHTML = `
          <thead>
            <tr>
              <th>Task case</th>
              <th>Suite</th>
              <th>Prior (150s / 180s cap)</th>
              <th>300s outcome</th>
              <th class="num">Main peak</th>
              <th class="num">Duration</th>
              <th class="num">Host edits</th>
            </tr>
          </thead>
          <tbody>
            ${bm.sensitivity300s
              .map(
                (s) => `
              <tr class="is-row-highlight">
                <td class="mono">${escapeHtml(s.caseId)}</td>
                <td>${escapeHtml(s.suite)}</td>
                <td>${escapeHtml(s.prior)}</td>
                <td class="is-verify"><strong>${escapeHtml(s.outcome)}</strong></td>
                <td class="num">${escapeHtml(s.peak)}</td>
                <td class="num">${escapeHtml(s.dur)}</td>
                <td class="num is-verify"><strong>${escapeHtml(s.mut)}</strong></td>
              </tr>`
              )
              .join("")}
          </tbody>`;
        if (fwFootnote) {
          fwFootnote.textContent =
            "All 4 previously timed-out cases completed cleanly within 300s (0/4 timeouts, 0 debris, 0 pre-verify host edits): Agentless 6/6 (100%), Serena 4/4 (100%, 123 total LSP calls), Trail of Bits 0.897 4-repo micro-F1. Source: docs/benchmarks/benchmark_addendum_20261219.json.";
        }
        return;
      }

      const ds = scope === "study9" ? bm.study9 : bm.table1Overlap8;
      if (fwCaption) fwCaption.textContent = ds.label;
      fwTable.innerHTML = `
        <thead>
          <tr>
            <th>Execution method</th>
            <th class="num">Pass</th>
            <th class="num">Median shrink</th>
            <th class="num">Main peak</th>
            <th class="num">Combined tokens</th>
            <th class="num">Host edited pre-verify</th>
            <th class="num">Main MCP</th>
          </tr>
        </thead>
        <tbody>
          ${ds.rows
            .map(
              (r) => `
            <tr class="${r.highlight ? "is-row-highlight" : ""}">
              <td>${escapeHtml(r.method)}</td>
              <td class="num">${escapeHtml(r.pass)}</td>
              <td class="num">${r.highlight ? `<strong>${escapeHtml(r.shrink)}</strong>` : escapeHtml(r.shrink)}</td>
              <td class="num ${r.highlight ? "is-verify" : ""}">${r.highlight ? `<strong>${escapeHtml(r.peak)}</strong>` : escapeHtml(r.peak)}</td>
              <td class="num">${r.totalBest ? `<strong>${escapeHtml(r.total)}</strong>` : escapeHtml(r.total)}</td>
              <td class="num ${r.highlight ? "is-verify" : ""}">${r.highlight ? `<strong>${escapeHtml(r.mutated)}</strong>` : escapeHtml(r.mutated)}</td>
              <td class="num">${escapeHtml(r.mcp)}</td>
            </tr>`
            )
            .join("")}
        </tbody>`;
      if (fwFootnote) fwFootnote.textContent = ds.footnote;
    };

    if (scopeTabs) {
      $$("[data-scope]", scopeTabs).forEach((btn) => {
        btn.addEventListener("click", () => {
          $$("[data-scope]", scopeTabs).forEach((b) => {
            const active = b === btn;
            b.classList.toggle("active", active);
            b.setAttribute("aria-selected", String(active));
          });
          renderFourWay(btn.dataset.scope || "overlap8");
        });
      });
    }
    renderFourWay("overlap8");

    // Clean Single-Unit 6-Upstream Tables (Peak | Combined Tokens | Quality & 300s)
    const peakTbl = $("#sixPeakTable");
    if (peakTbl) {
      peakTbl.innerHTML = `
        <thead>
          <tr>
            <th>Upstream</th>
            <th>Scope</th>
            <th class="num">Official</th>
            <th class="num">agpkg</th>
            <th class="num">Direct</th>
            <th class="num">Host edits (agpkg)</th>
          </tr>
        </thead>
        <tbody>
          ${bm.sixUpstreams
            .map(
              (u) => `
            <tr>
              <td><strong>${escapeHtml(u.upstream)}</strong></td>
              <td class="mono scope-note">${escapeHtml(u.scope)}</td>
              <td class="num">${escapeHtml(u.peakOff)}</td>
              <td class="num is-verify"><strong>${escapeHtml(u.peakAg)}</strong></td>
              <td class="num">${escapeHtml(u.peakDir)}</td>
              <td class="num is-verify"><strong>${escapeHtml(u.mutAg)}</strong></td>
            </tr>`
            )
            .join("")}
        </tbody>`;
    }

    const tokTbl = $("#sixTokensTable");
    if (tokTbl) {
      tokTbl.innerHTML = `
        <thead>
          <tr>
            <th>Upstream</th>
            <th>Scope</th>
            <th class="num">Official</th>
            <th class="num">agpkg</th>
            <th class="num">Direct</th>
          </tr>
        </thead>
        <tbody>
          ${bm.sixUpstreams
            .map(
              (u) => `
            <tr>
              <td><strong>${escapeHtml(u.upstream)}</strong></td>
              <td class="mono scope-note">${escapeHtml(u.scope)}</td>
              <td class="num">${u.totBest === "off" ? `<strong>${escapeHtml(u.totOff)}</strong>` : escapeHtml(u.totOff)}</td>
              <td class="num">${escapeHtml(u.totAg)}</td>
              <td class="num">${u.totBest === "dir" ? `<strong>${escapeHtml(u.totDir)}</strong>` : escapeHtml(u.totDir)}</td>
            </tr>`
            )
            .join("")}
        </tbody>`;
    }

    const qualTbl = $("#sixQualityTable");
    if (qualTbl) {
      qualTbl.innerHTML = `
        <thead>
          <tr>
            <th>Upstream</th>
            <th class="num">Official (matched cap)</th>
            <th class="num">agpkg (matched cap)</th>
            <th class="num">Direct (matched cap)</th>
            <th class="num">agpkg (300s addendum)</th>
          </tr>
        </thead>
        <tbody>
          ${bm.sixUpstreams
            .map(
              (u) => `
            <tr>
              <td><strong>${escapeHtml(u.upstream)}</strong><div class="scope-note mono">${escapeHtml(u.scope)}</div></td>
              <td class="num">${escapeHtml(u.qualOff)}</td>
              <td class="num"><strong>${escapeHtml(u.qualAg)}</strong></td>
              <td class="num">${escapeHtml(u.qualDir)}</td>
              <td class="num is-verify"><strong>${escapeHtml(u.recovery300s)}</strong></td>
            </tr>`
            )
            .join("")}
        </tbody>`;
    }

    // Evidence Appendix Tab Switcher
    const evTabs = $("#evidenceTabs");
    if (evTabs) {
      $$("[data-ev-tab]", evTabs).forEach((btn) => {
        btn.addEventListener("click", () => {
          const target = btn.dataset.evTab;
          $$("[data-ev-tab]", evTabs).forEach((b) => {
            const active = b === btn;
            b.classList.toggle("active", active);
            b.setAttribute("aria-selected", String(active));
          });
          $$("[data-ev-pane]").forEach((p) => p.classList.toggle("active", p.dataset.evPane === target));
        });
      });
    }
  })();

  // ---------- 7. Normalized 6-Axis Radar (Reproducible Formulas) ----------
  (function initInteractiveRadar() {
    const svgHost = $("#radarSvgHost");
    const pillsWrap = $("#radarArmPills");
    const summaryEl = $("#radarArmSummary");
    const cmpTable = $("#radarCompareTable");
    const formulaGrid = $("#radarFormulaGrid");
    const rd = DATA.radarData;
    if (!svgHost || !rd) return;

    const cx = 230;
    const cy = 195;
    const maxR = 128;
    const angles = rd.axes.map((_, i) => -Math.PI / 2 + (i * Math.PI * 2) / rd.axes.length);
    const ptFor = (val, i) => {
      const r = (Math.max(0, Math.min(100, val)) / 100) * maxR;
      return [cx + r * Math.cos(angles[i]), cy + r * Math.sin(angles[i])];
    };
    const pointsStr = (vals) => vals.map((v, i) => ptFor(v, i).map((n) => n.toFixed(1)).join(",")).join(" ");

    const rings = [33.3, 66.7, 100]
      .map((s, idx) => {
        const pts = angles
          .map((a) => `${(cx + (s / 100) * maxR * Math.cos(a)).toFixed(1)},${(cy + (s / 100) * maxR * Math.sin(a)).toFixed(1)}`)
          .join(" ");
        return `<polygon points="${pts}" fill="none" stroke="${idx === 2 ? "var(--border-strong)" : "var(--border)"}" stroke-width="${idx === 2 ? 1.2 : 0.9}"/>`;
      })
      .join("");

    const spokes = rd.axes
      .map((ax, i) => {
        const [x2, y2] = ptFor(100, i);
        const labelR = maxR + 22;
        const lx = cx + labelR * Math.cos(angles[i]);
        const ly = cy + labelR * Math.sin(angles[i]);
        const anchor = Math.abs(Math.cos(angles[i])) < 0.2 ? "middle" : Math.cos(angles[i]) > 0 ? "start" : "end";
        const yOff = i === 0 ? -8 : i === 3 ? 14 : 3;
        return `
          <line x1="${cx}" y1="${cy}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="var(--border)" stroke-width="0.9"/>
          <text x="${lx.toFixed(1)}" y="${(ly + yOff).toFixed(1)}" text-anchor="${anchor}" fill="var(--ink-strong)" font-size="11.5" font-weight="600">${escapeHtml(ax.label)}</text>
          <text id="radarAxisVal-${i}" x="${lx.toFixed(1)}" y="${(ly + yOff + 14).toFixed(1)}" text-anchor="${anchor}" fill="var(--ink-muted)" font-size="10.5" font-family="monospace"></text>`;
      })
      .join("");

    svgHost.innerHTML = `
      <svg viewBox="0 0 460 390" role="img" aria-label="Normalized 6-axis radar comparing agpkg, Official, and Direct">
        ${rings}
        ${spokes}
        <polygon id="radarPolyDirect" points="${pointsStr(rd.arms.direct.values)}" fill="var(--accent-blue)" fill-opacity="0.08" stroke="var(--accent-blue)" stroke-width="2" stroke-dasharray="3 3" stroke-linejoin="round"/>
        <polygon id="radarPolyOfficial" points="${pointsStr(rd.arms.official.values)}" fill="var(--accent-warn)" fill-opacity="0.10" stroke="var(--accent-warn)" stroke-width="2" stroke-dasharray="6 4" stroke-linejoin="round"/>
        <polygon id="radarPolyAgpkg" points="${pointsStr(rd.arms.agpkg.values)}" fill="var(--accent-verify)" fill-opacity="0.18" stroke="var(--accent-verify)" stroke-width="2.6" stroke-linejoin="round"/>
      </svg>`;

    const polyDirect = $("#radarPolyDirect", svgHost);
    const polyOfficial = $("#radarPolyOfficial", svgHost);
    const polyAgpkg = $("#radarPolyAgpkg", svgHost);

    if (formulaGrid) {
      formulaGrid.innerHTML = rd.axes
        .map((ax) => `<div class="formula-item"><strong>${escapeHtml(ax.label)}</strong>${escapeHtml(ax.formula)}</div>`)
        .join("");
    }

    const updateRadar = (armKey) => {
      if (pillsWrap) {
        $$("[data-arm]", pillsWrap).forEach((b) => b.classList.toggle("active", b.dataset.arm === armKey));
      }

      if (armKey === "all") {
        polyAgpkg.setAttribute("fill-opacity", "0.18");
        polyAgpkg.setAttribute("stroke-opacity", "1");
        polyOfficial.setAttribute("fill-opacity", "0.10");
        polyOfficial.setAttribute("stroke-opacity", "0.95");
        polyDirect.setAttribute("fill-opacity", "0.08");
        polyDirect.setAttribute("stroke-opacity", "0.95");

        if (summaryEl) {
          summaryEl.textContent =
            "All three arms overlaid on 0–100 normalized axes. Exact formulas are listed below; use the Peak context, Combined tokens, and Quality tabs for raw single-unit values.";
        }
        rd.axes.forEach((_, i) => {
          const el = $(`#radarAxisVal-${i}`, svgHost);
          if (el) el.textContent = `${rd.arms.agpkg.values[i]} / ${rd.arms.official.values[i]} / ${rd.arms.direct.values[i]}`;
        });
        if (cmpTable) {
          cmpTable.innerHTML = `
            <thead><tr><th>Upstream</th><th class="num">agpkg</th><th class="num">Official</th><th class="num">Direct</th></tr></thead>
            <tbody>
              ${rd.upstreams
                .map(
                  (u) => `
                <tr>
                  <td><strong>${escapeHtml(u.name)}</strong></td>
                  <td class="num is-verify"><strong>${escapeHtml(u.agpkg.val)}</strong></td>
                  <td class="num">${escapeHtml(u.official.val)}</td>
                  <td class="num">${escapeHtml(u.direct.val)}</td>
                </tr>`
                )
                .join("")}
            </tbody>`;
        }
        return;
      }

      const arm = rd.arms[armKey];
      polyAgpkg.setAttribute("fill-opacity", armKey === "agpkg" ? "0.22" : "0.03");
      polyAgpkg.setAttribute("stroke-opacity", armKey === "agpkg" ? "1" : "0.25");
      polyOfficial.setAttribute("fill-opacity", armKey === "official" ? "0.20" : "0.03");
      polyOfficial.setAttribute("stroke-opacity", armKey === "official" ? "1" : "0.25");
      polyDirect.setAttribute("fill-opacity", armKey === "direct" ? "0.18" : "0.03");
      polyDirect.setAttribute("stroke-opacity", armKey === "direct" ? "1" : "0.25");

      if (summaryEl) summaryEl.innerHTML = `<strong>${escapeHtml(arm.label)}</strong> — ${escapeHtml(arm.summary)}`;
      rd.axes.forEach((_, i) => {
        const el = $(`#radarAxisVal-${i}`, svgHost);
        if (el) el.textContent = `${arm.values[i]} / 100`;
      });
      if (cmpTable) {
        cmpTable.innerHTML = `
          <thead><tr><th>Upstream</th><th class="num">${escapeHtml(arm.label)} result</th><th>Scope &amp; notes</th></tr></thead>
          <tbody>
            ${rd.upstreams
              .map(
                (u) => `
              <tr>
                <td><strong>${escapeHtml(u.name)}</strong></td>
                <td class="num"><strong>${escapeHtml(u[armKey].val)}</strong></td>
                <td class="mono scope-note">${escapeHtml(u[armKey].sub)}</td>
              </tr>`
              )
              .join("")}
          </tbody>`;
      }
    };

    if (pillsWrap) {
      $$("[data-arm]", pillsWrap).forEach((btn) => {
        btn.addEventListener("click", () => updateRadar(btn.dataset.arm || "all"));
      });
    }
    updateRadar("all");
  })();

  // ---------- 8. Figure Lightbox ----------
  if (figLightbox && figLightboxImg) {
    $$("[data-lightbox-src]").forEach((el) => {
      el.addEventListener("click", () => {
        lastFocusedEl = document.activeElement;
        closeAllModals(false);
        figLightboxImg.src = el.getAttribute("data-lightbox-src") || "";
        figLightboxImg.alt = el.getAttribute("data-lightbox-alt") || "";
        figLightbox.classList.add("open");
        syncModalScrollLock();
        if (figLightboxClose) figLightboxClose.focus();
      });
    });
    figLightbox.addEventListener("click", (e) => {
      if (e.target === figLightbox || e.target === figLightboxClose) {
        closeAllModals(true);
      }
    });
  }

  // ---------- 9. Chapter 4: Inspectable 5-Layer Architecture Blueprint ----------
  const BP_LAYERS = [
    {
      id: "host",
      counter: "BOUNDARY 1 / 5 · HOST",
      title: "Host process (main session)",
      desc: "Runs your existing coding harness with a compact project-local bootloader. Never loads specialist MCP suites or mutates global dotfiles.",
      owns: "Main coding session, project-local bootloader, final git apply approval",
      restrictions: "Never writes to ~/.claude, ~/.codex, ~/.dsh, or ~/.gemini",
      enforcement: "Zero-daemon CLI; project-local quickstart files only",
      command: "agpkg quickstart --target . --harness auto --json",
    },
    {
      id: "store",
      counter: "BOUNDARY 2 / 5 · ENV STORE",
      title: "$AGPKG_HOME environment store",
      desc: "Separates upstream package revisions, private Python virtualenvs, CLI shims, and run-scoped MCP configs outside your project tree.",
      owns: "store/ (40-char SHA checkouts), envs/ (.venv + shims), runs/ (worktrees + diffs)",
      restrictions: "Never pollutes your repository virtualenv or global site-packages",
      enforcement: "upstream.lock 40-char Git SHA pinning + 0600 MCP backups",
      command: "agpkg install nanolize && agpkg env inspect nanolize --json",
    },
    {
      id: "sandbox",
      counter: "BOUNDARY 3 / 5 · EPHEMERAL WORKSPACE",
      title: "Isolated worktree & native subagent permissions",
      desc: "Executes read-only and writable native subagents inside a detached Git worktree (or ro-snapshot) with hidden paths stripped and .git history sealed.",
      owns: "Detached worktree copy, BOOT-<role>.md, run-scoped MCP tools",
      restrictions: "Writes stay inside the detached worktree; stripped hidden_paths are absent from disk and sealed .git history",
      enforcement: "Native harness RO/RW permissions + worktree isolation; optional OS confinement tested on macOS Seatbelt (6/6 deny probes) and Linux bwrap (6 Docker runs)",
      command: "agpkg prepare agentless::localizer --target . --harness claude --freeze --json",
    },
    {
      id: "gate",
      counter: "BOUNDARY 4 / 5 · VERIFICATION GATE",
      title: "Host SHA-256 verification gate",
      desc: "Executes outside the worktree with zero LLM API keys. Re-hashes every frozen path via os.O_NOFOLLOW before running tests.",
      owns: "Frozen file SHA-256 manifest, test execution verdict, apply eligibility",
      restrictions: "Cannot be bypassed by file edits or symlinks inside the worktree",
      enforcement: "os.O_NOFOLLOW hash check; 1-byte edit exits 5 (FAIL_TAMPERED, 5/5 adversarial probes blocked)",
      command: "agpkg verify <run_id> --json && agpkg apply <run_id> --check",
    },
    {
      id: "flow",
      counter: "BOUNDARY 5 / 5 · COMPOSITION",
      title: "FLOW.md state machine",
      desc: "Chains multiple fresh subagent stages on one shared ephemeral worktree using deterministic loops, diff hooks, git checkpoints, and automatic rollback.",
      owns: "Stage transitions, worktree git checkpoints, rollback on gate failure",
      restrictions: "Never promotes an unverified stage delta to the host repository",
      enforcement: "Zero-LLM host gates (gate::freeze, gate::verify, gate::rollback)",
      command: "agpkg flow run flows/dev-ship-loop.flow.md --target .",
    },
  ];

  (function initSystemsBlueprint() {
    const host = $("#archSvgHost");
    const mobileList = $("#archMobileList");
    const pillsWrap = $("#bpLayerPills");
    const titleEl = $("#archStepTitle");
    const descEl = $("#archStepDesc");
    const counterEl = $("#archStepCounter");
    const kvEl = $("#archInspectorKv");
    const cmdWrap = $("#archCmdWrap");
    const cmdCode = $("#archCmdCode");
    const prevBtn = $("#archPrevBtn");
    const stepBtn = $("#archStepBtn");
    const resetBtn = $("#archResetBtn");

    if (!host) return;

    host.innerHTML = `
      <svg viewBox="0 0 760 468" role="img" aria-label="Execution boundary diagram showing Host, AGPKG_HOME, Ephemeral Workspace, SHA-256 Gate, and FLOW.md">
        <g class="bp-connector" data-bp-edges="host,store">
          <line x1="340" y1="62" x2="386" y2="62" stroke="var(--accent-blue)" stroke-width="1.8"/>
          <polygon points="384,58 392,62 384,66" fill="var(--accent-blue)"/>
        </g>
        <g class="bp-connector" data-bp-edges="host,sandbox">
          <line x1="200" y1="104" x2="200" y2="144" stroke="var(--accent-blue)" stroke-width="1.8"/>
          <polygon points="196,142 200,150 204,142" fill="var(--accent-blue)"/>
        </g>
        <g class="bp-connector" data-bp-edges="store,sandbox">
          <line x1="452" y1="104" x2="452" y2="144" stroke="var(--border-strong)" stroke-width="1.6"/>
          <polygon points="448,142 452,150 456,142" fill="var(--border-strong)"/>
        </g>
        <g class="bp-connector" data-bp-edges="sandbox,gate">
          <line x1="504" y1="248" x2="544" y2="248" stroke="var(--accent-blue)" stroke-width="2"/>
          <polygon points="542,244 550,248 542,252" fill="var(--accent-blue)"/>
        </g>
        <g class="bp-connector" data-bp-edges="gate,flow">
          <line x1="600" y1="336" x2="600" y2="370" stroke="var(--accent-verify)" stroke-width="1.8"/>
          <polygon points="596,368 600,376 604,368" fill="var(--accent-verify)"/>
          <line x1="692" y1="336" x2="692" y2="370" stroke="var(--accent-fail)" stroke-width="1.6" stroke-dasharray="4 3"/>
          <polygon points="688,368 692,376 696,368" fill="var(--accent-fail)"/>
        </g>
        <g class="bp-connector" data-bp-edges="flow,sandbox">
          <line x1="200" y1="376" x2="200" y2="344" stroke="var(--accent-verify)" stroke-width="1.6" stroke-dasharray="4 3"/>
          <polygon points="196,346 200,338 204,346" fill="var(--accent-verify)"/>
        </g>

        <g class="bp-layer" data-bp-node="host" tabindex="0" role="button" aria-label="Inspect Host Process boundary">
          <rect class="bp-outer" x="20" y="20" width="320" height="84" rx="6" fill="var(--svg-bg)" stroke="var(--border-strong)" stroke-width="1.5"/>
          <text x="36" y="44" fill="var(--ink-muted)" font-size="11" font-weight="600" font-family="monospace">01 · HOST PROCESS</text>
          <text x="36" y="68" fill="var(--ink-strong)" font-size="15" font-weight="600">Main Coding Session</text>
          <text x="36" y="88" fill="var(--ink-muted)" font-size="12" font-family="monospace">Claude · Codex · dsh · Antigravity</text>
        </g>

        <g class="bp-layer" data-bp-node="store" tabindex="0" role="button" aria-label="Inspect AGPKG_HOME store boundary">
          <rect class="bp-outer" x="392" y="20" width="348" height="84" rx="6" fill="var(--svg-bg)" stroke="var(--border-strong)" stroke-width="1.5"/>
          <text x="408" y="44" fill="var(--ink-muted)" font-size="11" font-weight="600" font-family="monospace">02 · $AGPKG_HOME</text>
          <text x="408" y="68" fill="var(--ink-strong)" font-size="15" font-weight="600">Isolated Env &amp; Revision Store</text>
          <text x="408" y="88" fill="var(--ink-muted)" font-size="12" font-family="monospace">envs/ (.venv) · store/ (SHA) · runs/</text>
        </g>

        <g class="bp-layer" data-bp-node="sandbox" tabindex="0" role="button" aria-label="Inspect Ephemeral Workspace boundary">
          <rect class="bp-outer" x="20" y="150" width="484" height="186" rx="6" fill="var(--svg-sub)" stroke="var(--border-strong)" stroke-width="1.8" stroke-dasharray="6 4"/>
          <text x="36" y="176" fill="var(--ink-muted)" font-size="11" font-weight="600" font-family="monospace">03 · EPHEMERAL WORKSPACE &amp; SUBAGENTS</text>

          <rect x="36" y="192" width="214" height="54" rx="4" fill="var(--svg-bg)" stroke="var(--border)" stroke-width="1.2"/>
          <text x="48" y="214" fill="var(--ink-strong)" font-size="13" font-weight="600" font-family="monospace">git worktree add</text>
          <text x="48" y="233" fill="var(--ink-muted)" font-size="11.5">Detached ephemeral copy</text>

          <rect x="268" y="192" width="220" height="54" rx="4" fill="var(--svg-bg)" stroke="var(--border)" stroke-width="1.2"/>
          <text x="280" y="214" fill="var(--ink-strong)" font-size="13" font-weight="600" font-family="monospace">seal_workspace()</text>
          <text x="280" y="233" fill="var(--ink-muted)" font-size="11.5">Strip hidden paths · seal .git</text>

          <rect x="36" y="262" width="214" height="58" rx="4" fill="var(--svg-bg)" stroke="var(--accent-blue-border)" stroke-width="1.4"/>
          <text x="48" y="285" fill="var(--ink-strong)" font-size="13.5" font-weight="600">Read-Only Subagent</text>
          <text x="48" y="305" fill="var(--accent-blue)" font-size="11.5" font-family="monospace">agpkg-runner-ro · 0 writes</text>

          <line x1="250" y1="291" x2="262" y2="291" stroke="var(--accent-blue)" stroke-width="1.6"/>
          <polygon points="260,287 268,291 260,295" fill="var(--accent-blue)"/>

          <rect x="268" y="262" width="220" height="58" rx="4" fill="var(--svg-bg)" stroke="var(--accent-verify-border)" stroke-width="1.4"/>
          <text x="280" y="285" fill="var(--ink-strong)" font-size="13.5" font-weight="600">Writable Subagent</text>
          <text x="280" y="305" fill="var(--accent-verify)" font-size="11.5" font-family="monospace">agpkg-runner · scoped tools</text>
        </g>

        <g class="bp-layer" data-bp-node="gate" tabindex="0" role="button" aria-label="Inspect Host SHA-256 Gate boundary">
          <rect class="bp-outer" x="550" y="150" width="190" height="186" rx="6" fill="var(--svg-verify-bg)" stroke="var(--accent-verify)" stroke-width="1.8"/>
          <text x="564" y="176" fill="var(--accent-verify)" font-size="11" font-weight="600" font-family="monospace">04 · HOST GATE</text>
          <text x="564" y="200" fill="var(--ink-strong)" font-size="14.5" font-weight="600">SHA-256 Verify</text>
          <text x="564" y="220" fill="var(--ink-muted)" font-size="11.5" font-family="monospace">O_NOFOLLOW · 0 API keys</text>

          <rect x="564" y="246" width="76" height="70" rx="4" fill="var(--svg-bg)" stroke="var(--accent-verify)" stroke-width="1.5"/>
          <text x="602" y="276" text-anchor="middle" fill="var(--accent-verify)" font-size="12.5" font-weight="600" font-family="monospace">PASS</text>
          <text x="602" y="296" text-anchor="middle" fill="var(--ink-muted)" font-size="11" font-family="monospace">apply</text>

          <rect x="650" y="246" width="76" height="70" rx="4" fill="var(--svg-fail-bg)" stroke="var(--accent-fail)" stroke-width="1.5"/>
          <text x="688" y="276" text-anchor="middle" fill="var(--accent-fail)" font-size="12" font-weight="600" font-family="monospace">EXIT 5</text>
          <text x="688" y="296" text-anchor="middle" fill="var(--accent-fail)" font-size="11" font-family="monospace">reject</text>
        </g>

        <g class="bp-layer" data-bp-node="flow" tabindex="0" role="button" aria-label="Inspect FLOW.md state machine boundary">
          <rect class="bp-outer" x="20" y="376" width="720" height="72" rx="6" fill="var(--svg-bg)" stroke="var(--border-strong)" stroke-width="1.5"/>
          <text x="36" y="402" fill="var(--ink-muted)" font-size="11" font-weight="600" font-family="monospace">05 · FLOW.MD COMPOSITION</text>
          <text x="36" y="426" fill="var(--ink-strong)" font-size="14" font-weight="600">Shared worktree loops, diff hooks, git checkpoints, and fail-closed rollback</text>
        </g>
      </svg>`;

    if (mobileList) {
      mobileList.innerHTML = BP_LAYERS.map(
        (l, idx) => `
        <button type="button" class="bp-mobile-item" data-bp-mobile="${escapeHtml(l.id)}">
          <strong>0${idx + 1} · ${escapeHtml(l.title)}</strong>
          <span>${escapeHtml(l.owns)}</span>
        </button>`
      ).join("");
    }

    const layerNodes = $$("[data-bp-node]", host);
    const connectors = $$("[data-bp-edges]", host);
    const pills = pillsWrap ? $$("[data-bp-layer]", pillsWrap) : [];
    const mobileItems = mobileList ? $$("[data-bp-mobile]", mobileList) : [];

    let selectedLayer = "all";

    const applyLayer = (layerId) => {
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
      pills.forEach((p) => p.classList.toggle("active", p.getAttribute("data-bp-layer") === (isAll ? "all" : layerId)));
      mobileItems.forEach((m) => m.classList.toggle("active", m.getAttribute("data-bp-mobile") === layerId));

      if (isAll) {
        if (counterEl) counterEl.textContent = "ALL 5 BOUNDARIES";
        if (titleEl) titleEl.textContent = "Execution boundary map";
        if (descEl) descEl.textContent = "Select any boundary in the diagram or toolbar to inspect what it owns, its restrictions, and how it is enforced.";
        if (kvEl) {
          kvEl.innerHTML = `
            <div><dt>Trust model</dt><dd>Specialists are treated as untrusted writers inside an ephemeral worktree.</dd></div>
            <div><dt>Verification location</dt><dd>Outside the worktree, in a zero-API-key host process.</dd></div>
            <div><dt>Landing behavior</dt><dd>Fail-closed: only verified PASS runs can reach git apply.</dd></div>`;
        }
        if (cmdWrap) cmdWrap.hidden = true;
        return;
      }

      const info = BP_LAYERS.find((l) => l.id === layerId);
      if (!info) return;
      if (counterEl) counterEl.textContent = info.counter;
      if (titleEl) titleEl.textContent = info.title;
      if (descEl) descEl.textContent = info.desc;
      if (kvEl) {
        kvEl.innerHTML = `
          <div><dt>Owns</dt><dd>${escapeHtml(info.owns)}</dd></div>
          <div><dt>Restrictions</dt><dd>${escapeHtml(info.restrictions)}</dd></div>
          <div><dt>Enforcement</dt><dd>${escapeHtml(info.enforcement)}</dd></div>`;
      }
      if (cmdWrap && cmdCode) {
        cmdWrap.hidden = false;
        cmdCode.textContent = info.command;
      }
    };

    layerNodes.forEach((g) => {
      const id = g.getAttribute("data-bp-node");
      g.addEventListener("click", () => {
        selectedLayer = selectedLayer === id ? "all" : id;
        applyLayer(selectedLayer);
      });
      g.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          selectedLayer = selectedLayer === id ? "all" : id;
          applyLayer(selectedLayer);
        }
      });
    });

    pills.forEach((btn) => {
      btn.addEventListener("click", () => {
        selectedLayer = btn.getAttribute("data-bp-layer") || "all";
        applyLayer(selectedLayer);
      });
    });

    mobileItems.forEach((btn) => {
      btn.addEventListener("click", () => {
        selectedLayer = btn.getAttribute("data-bp-mobile") || "all";
        applyLayer(selectedLayer);
      });
    });

    if (prevBtn) {
      prevBtn.addEventListener("click", () => {
        const idx = BP_LAYERS.findIndex((l) => l.id === selectedLayer);
        selectedLayer = idx <= 0 ? BP_LAYERS[BP_LAYERS.length - 1].id : BP_LAYERS[idx - 1].id;
        applyLayer(selectedLayer);
      });
    }
    if (stepBtn) {
      stepBtn.addEventListener("click", () => {
        const idx = BP_LAYERS.findIndex((l) => l.id === selectedLayer);
        selectedLayer = idx >= BP_LAYERS.length - 1 ? "all" : BP_LAYERS[idx + 1].id;
        applyLayer(selectedLayer);
      });
    }
    if (resetBtn) {
      resetBtn.addEventListener("click", () => {
        selectedLayer = "all";
        applyLayer("all");
      });
    }

    // Start in Overview so all 5 boundaries render at full readable contrast
    applyLayer("all");
  })();

  // ---------- 10. Synchronized FLOW.md Runner (Simplified Excerpt) ----------
  const FLOW_SOURCE = [
    "## Flow",
    "1. [agent] plan::local::brainstorm::main",
    "2. [tool] gate::freeze(tests/**)",
    "3. [tool] loop (max=5, until: pytest passes):",
    "   - [agent] build::local::coder::main",
    "   - [agent] build::local::debugger::main (when: tests_failed)",
    "4. [agent] verify::local::verifier::main",
    "5. [tool] gate::verify",
    "",
    "## Hooks (simplified)",
    "- polish_large_diff [tool] hook (on: after_loop_iter,",
    "  when: diff_lines >= 120 OR main_agent: ...): researchboost -> nanolize -> review",
  ];

  const FLOW_STAGES = [
    {
      num: "01",
      label: "brainstorm [RO]",
      meta: "Read-only plan",
      lines: [1],
      tone: "",
      status: "STAGE 1 / 6 · PLAN",
      diff: "0 files changed",
      title: "Stage 1 · Read-only architectural planning",
      desc: "Runs plan::local::brainstorm::main inside an isolated worktree with write tools disabled, handing a concise edit plan to downstream stages.",
      ckpts: [{ id: "ckpt-0 (base)", rolled: false }],
    },
    {
      num: "02",
      label: "gate::freeze(tests/**)",
      meta: "Host SHA-256",
      lines: [2],
      tone: "is-verify",
      status: "STAGE 2 / 6 · FROZEN",
      diff: "tests/** hashed",
      title: "Stage 2 · Zero-LLM host freeze gate",
      desc: "Host hashes tests/** into an external SHA-256 manifest before any writable subagent executes.",
      ckpts: [{ id: "ckpt-0 (base)", rolled: false }, { id: "manifest: tests/**", rolled: false }],
    },
    {
      num: "03",
      label: "loop: coder + debugger",
      meta: "Writable worktree",
      lines: [3, 4, 5],
      tone: "",
      status: "STAGE 3 / 6 · LOOP",
      diff: "src/ edited · ckpt-1",
      title: "Stage 3 · Conditional build & debug loop",
      desc: "coder implements minimal src/ edits; debugger wakes only if pytest fails (when: tests_failed). Verified loop state commits ckpt-1.",
      ckpts: [{ id: "ckpt-0", rolled: false }, { id: "ckpt-1 (green tests)", rolled: false }],
    },
    {
      num: "04",
      label: "verifier [RO]",
      meta: "Fresh audit",
      lines: [6],
      tone: "",
      status: "STAGE 4 / 6 · AUDIT",
      diff: "0 author bias",
      title: "Stage 4 · Independent read-only verifier",
      desc: "A fresh agpkg-runner-ro subagent audits the diff boundaries, invariants, and test coverage without author context bias.",
      ckpts: [{ id: "ckpt-0", rolled: false }, { id: "ckpt-1", rolled: false }, { id: "audit: PASS", rolled: false }],
    },
    {
      num: "05",
      label: "gate::verify",
      meta: "Host SHA-256",
      lines: [7],
      tone: "is-verify",
      status: "STAGE 5 / 6 · VERIFIED",
      diff: "0 tamper · PASS",
      title: "Stage 5 · Host SHA-256 & test gate",
      desc: "Host re-checks tests/** with os.O_NOFOLLOW in a zero-API-key env and executes pytest before certifying the run.",
      ckpts: [{ id: "ckpt-0", rolled: false }, { id: "ckpt-1", rolled: false }, { id: "SHA-256 PASS", rolled: false }],
    },
    {
      num: "06",
      label: "agpkg apply",
      meta: "Explicit approval",
      lines: [7],
      tone: "is-verify",
      status: "STAGE 6 / 6 · READY",
      diff: "git apply --check",
      title: "Stage 6 · Explicit host landing",
      desc: "Verified patch is eligible for agpkg apply <run_id> --branch. Host repository stayed unchanged through every preceding stage.",
      ckpts: [{ id: "ckpt-1 verified", rolled: false }, { id: "ready for apply", rolled: false }],
    },
    {
      num: "HK",
      label: "hook: polish_large_diff",
      meta: "diff_lines >= 120",
      lines: [10, 11],
      tone: "is-warn",
      status: "HOOK TRIGGERED",
      diff: "diff_lines: +142 >= 120",
      title: "Hook fired · diff_lines >= 120",
      desc: "Host checks git diff --numstat after the loop iteration. Crossing 120 lines (or main_agent review trigger) dispatches researchboost -> nanolize -> deep-code-review on the same checkpointed worktree.",
      ckpts: [{ id: "ckpt-0", rolled: false }, { id: "ckpt-1", rolled: false }, { id: "hook: polish", rolled: false }],
    },
    {
      num: "RB",
      label: "gate::rollback",
      meta: "Exit 5 · Restored",
      lines: [2, 7],
      tone: "is-fail",
      status: "FAIL_TAMPERED · ROLLBACK",
      diff: "exit 5 → ckpt-1",
      title: "Tamper caught · Rolled back to ckpt-1",
      desc: "A 1-byte edit to frozen tests/** triggered FAIL_TAMPERED (exit 5). The execution pointer rolls back to ckpt-1 and blocks host application.",
      ckpts: [{ id: "ckpt-0", rolled: false }, { id: "ckpt-1 (restored)", rolled: false }, { id: "tampered delta", rolled: true }],
    },
  ];

  (function initFlowRunner() {
    const srcEl = $("#flowSourceLines");
    const listEl = $("#flowStageList");
    const statusPill = $("#flowSimStatusPill");
    const titleEl = $("#flowSimTitle");
    const diffEl = $("#flowSimDiffPill");
    const descEl = $("#flowSimDesc");
    const ckptsEl = $("#flowSimCkpts");
    if (!srcEl || !listEl) return;

    let idx = 2;

    const renderFlow = () => {
      const st = FLOW_STAGES[idx];
      const isHook = idx === 6;
      const isRollback = idx === 7;

      srcEl.innerHTML = FLOW_SOURCE.map((line, i) => {
        const hit = st.lines.includes(i);
        const cls = hit ? (isRollback ? "is-fail-lit" : isHook ? "is-warn-lit" : "is-lit") : "";
        return `<li class="${cls}"><span class="ln">${i + 1}</span><span>${escapeHtml(line || " ")}</span></li>`;
      }).join("");

      listEl.innerHTML = FLOW_STAGES.slice(0, 6)
        .map((item, i) => {
          const isFailed = isRollback && i === 4;
          const isActive = (!isHook && !isRollback && i === idx) || (isHook && i === 2) || (isRollback && i === 2);
          const isDone = (!isHook && !isRollback && i < idx) || ((isHook || isRollback) && i < 2);
          const cls = [
            "flow-stage-btn",
            isFailed ? "is-failed" : isActive ? "is-active" : isDone ? "is-done" : "",
          ]
            .filter(Boolean)
            .join(" ");
          const mark = isFailed ? "✕" : isDone ? "✓" : isActive ? "●" : "○";
          return `<li><button type="button" class="${cls}" data-flow-idx="${i}"><span>${mark} ${escapeHtml(item.num)}</span><span>${escapeHtml(item.label)}</span><span class="flow-stage-meta">${escapeHtml(item.meta)}</span></button></li>`;
        })
        .join("");

      $$("[data-flow-idx]", listEl).forEach((btn) => {
        btn.addEventListener("click", () => {
          idx = Number(btn.dataset.flowIdx);
          renderFlow();
        });
      });

      if (statusPill) {
        statusPill.textContent = st.status;
        statusPill.className = `mono flow-status-pill ${st.tone}`;
      }
      if (titleEl) titleEl.textContent = st.title;
      if (diffEl) diffEl.textContent = st.diff;
      if (descEl) descEl.textContent = st.desc;
      if (ckptsEl) {
        ckptsEl.innerHTML =
          `<span class="scope-note">Checkpoints:</span>` +
          st.ckpts.map((c) => `<span class="ckpt-tag ${c.rolled ? "is-rolled" : ""}">${escapeHtml(c.id)}</span>`).join("");
      }
    };

    const prevBtn = $("#flowSimPrevBtn");
    const nextBtn = $("#flowSimNextBtn");
    const hookBtn = $("#flowSimHookBtn");
    const rbBtn = $("#flowSimRollbackBtn");
    const resetBtn = $("#flowSimResetBtn");

    if (prevBtn) prevBtn.addEventListener("click", () => { idx = idx > 5 ? 2 : Math.max(0, idx - 1); renderFlow(); });
    if (nextBtn) nextBtn.addEventListener("click", () => { idx = idx >= 5 ? 0 : idx + 1; renderFlow(); });
    if (hookBtn) hookBtn.addEventListener("click", () => { idx = 6; renderFlow(); });
    if (rbBtn) rbBtn.addEventListener("click", () => { idx = 7; renderFlow(); });
    if (resetBtn) resetBtn.addEventListener("click", () => { idx = 0; renderFlow(); });

    renderFlow();
  })();

  // ---------- 11. Chapter 5: Master / Detail Package Browser ----------
  const PKG_GROUPS = [
    { key: "plan", label: "Plan" },
    { key: "build", label: "Build" },
    { key: "optimize", label: "Optimize" },
    { key: "verify", label: "Verify" },
    { key: "Env Tool Pack", label: "Tool packs" },
  ];

  let selectedAgentId = DATA.agents[0].id;
  let filterQuery = "";
  let pkgDetailTab = "workflow";
  let wfMode = "dual";
  let wfStep = 0;

  const pkgTree = $("#agentGrid");
  const pkgFilterInput = $("#pkgFilterInput");
  const mobilePkgSelect = $("#mobilePkgSelect");
  const wfToolbarControls = $("#wfToolbarControls");

  const getCurrentAgent = () => DATA.agents.find((a) => a.id === selectedAgentId) || DATA.agents[0];

  const maxWfSteps = (agent) => {
    if (wfMode === "upstream") return agent.upstreamFlow.length;
    if (wfMode === "agpkg") return agent.agpkgFlow.length;
    return Math.max(agent.upstreamFlow.length, agent.agpkgFlow.length);
  };

  function typeColor(t) {
    if (t === "ro") return "var(--accent-blue)";
    if (t === "rw") return "var(--accent-verify)";
    if (t === "firewall") return "var(--accent-warn)";
    if (t === "verify") return "var(--accent-verify)";
    if (t === "store") return "var(--accent-blue)";
    return "var(--ink-strong)";
  }

  function renderMobileSelect() {
    if (!mobilePkgSelect) return;
    mobilePkgSelect.innerHTML = PKG_GROUPS.map((g) => {
      const items = DATA.agents.filter((a) => a.category === g.key);
      if (!items.length) return "";
      return `<optgroup label="${escapeHtml(g.label)}">${items
        .map((a) => `<option value="${escapeHtml(a.id)}" ${a.id === selectedAgentId ? "selected" : ""}>${escapeHtml(a.displayName || a.shortName)}</option>`)
        .join("")}</optgroup>`;
    }).join("");
  }

  function renderPkgTree() {
    if (!pkgTree) return;
    const q = filterQuery.trim().toLowerCase();
    const sections = PKG_GROUPS.map((g) => {
      const items = DATA.agents.filter((a) => {
        if (a.category !== g.key) return false;
        if (!q) return true;
        return `${a.name} ${a.displayName || ""} ${a.shortName} ${a.coord} ${a.summary}`.toLowerCase().includes(q);
      });
      if (!items.length) return "";
      return `
        <div>
          <div class="pkg-group-title mono">${escapeHtml(g.label)}</div>
          ${items
            .map((a) => {
              const isSel = a.id === selectedAgentId;
              return `<button type="button" class="pkg-item-btn ${isSel ? "selected" : ""}" data-tile-agent="${escapeHtml(a.id)}" role="option" aria-selected="${isSel}"><span>${escapeHtml(a.displayName || a.shortName)}</span></button>`;
            })
            .join("")}
        </div>`;
    })
      .filter(Boolean)
      .join("");

    pkgTree.innerHTML = sections || `<div class="scope-note" style="padding:10px;">No matching packages.</div>`;
    $$("[data-tile-agent]", pkgTree).forEach((btn) => {
      btn.addEventListener("click", () => selectAgent(btn.dataset.tileAgent, false));
    });
  }

  function renderWorkflowViews(agent) {
    const host = $("#wfSvgHost");
    const mobileHost = $("#wfMobileSteps");
    const showUp = wfMode === "dual" || wfMode === "upstream";
    const showAg = wfMode === "dual" || wfMode === "agpkg";

    // Mobile accessible ordered step cards (<640px)
    if (mobileHost) {
      const total = maxWfSteps(agent);
      let cards = "";
      for (let i = 0; i < total; i++) {
        const u = agent.upstreamFlow[Math.min(i, agent.upstreamFlow.length - 1)];
        const a = agent.agpkgFlow[Math.min(i, agent.agpkgFlow.length - 1)];
        const isAct = i === wfStep;
        const heading =
          wfMode === "upstream"
            ? `U${i + 1} · ${u.title}`
            : wfMode === "agpkg"
              ? `A${i + 1} · ${a.title}`
              : `${u.title} ⇄ ${a.title}`;
        const sub =
          wfMode === "upstream" ? u.role : wfMode === "agpkg" ? a.role : `Upstream: ${u.role} · agpkg: ${a.role}`;
        cards += `
          <li>
            <button type="button" class="wf-mobile-step ${isAct ? "active" : ""}" data-wf-step="${i}">
              <div class="wms-head mono">STAGE ${i + 1} / ${total}</div>
              <strong>${escapeHtml(heading)}</strong>
              <span class="mono">${escapeHtml(sub)}</span>
            </button>
          </li>`;
      }
      mobileHost.innerHTML = cards;
    }

    if (host) {
      const svgH = wfMode === "dual" ? 316 : 162;

      const drawTrack = (steps, yTop, trackLabel, trackColor, prefix) => {
        const count = steps.length;
        const totalW = 840;
        const gap = 20;
        const nodeW = Math.floor((totalW - gap * (count - 1)) / count);
        const nodeH = 92;
        const startX = 24;
        const maxChars = count >= 4 ? 20 : 28;

        let out = `<text x="${startX}" y="${yTop - 10}" fill="${trackColor}" font-size="11" font-weight="600" font-family="monospace" letter-spacing="0.05em">${trackLabel}</text>`;
        const centers = [];

        steps.forEach((st, i) => {
          const x = startX + i * (nodeW + gap);
          const y = yTop;
          centers.push({ cx: x + nodeW / 2, top: y, bottom: y + nodeH });
          const stepIdx = Math.min(wfStep, count - 1);
          const isAct = i === stepIdx;
          const c = typeColor(st.type);

          if (i < count - 1) {
            const x1 = x + nodeW;
            const x2 = x + nodeW + gap;
            const midY = y + nodeH / 2;
            const isLit = i < stepIdx;
            out += `<line x1="${x1}" y1="${midY}" x2="${x2}" y2="${midY}" stroke="${isLit ? trackColor : "var(--border-strong)"}" stroke-width="${isLit ? 2 : 1.4}"/>`;
          }

          const lines = splitTwoLines(st.title, maxChars);
          const roleLine = st.role.length > maxChars + 5 ? st.role.slice(0, maxChars + 3) + "…" : st.role;
          const stroke = isAct ? c : "var(--border-strong)";

          out += `
            <g class="node-card ${isAct ? "active" : ""}" data-wf-step="${i}" tabindex="0" role="button" aria-label="${escapeHtml(st.title)}: ${escapeHtml(st.role)}">
              <rect class="node-rect" x="${x}" y="${y}" width="${nodeW}" height="${nodeH}" fill="var(--svg-bg)" stroke="${stroke}" />
              <rect x="${x}" y="${y}" width="${nodeW}" height="3" fill="${c}" opacity="${isAct ? 1 : 0.35}" />
              <text x="${x + 10}" y="${y + 20}" fill="${c}" font-size="10" font-weight="600" font-family="monospace">${prefix}${i + 1} · ${escapeHtml(st.type.toUpperCase())}</text>
              <text x="${x + 10}" y="${y + 40}" fill="var(--ink-strong)" font-size="12.5" font-weight="600">${escapeHtml(lines[0])}</text>
              ${lines[1] ? `<text x="${x + 10}" y="${y + 56}" fill="var(--ink-strong)" font-size="12.5" font-weight="600">${escapeHtml(lines[1])}</text>` : ""}
              <text x="${x + 10}" y="${y + 78}" fill="var(--ink-muted)" font-size="10.5" font-family="monospace">${escapeHtml(roleLine)}</text>
            </g>`;
        });

        return { markup: out, centers };
      };

      let svgBody = "";
      let upRes = null;
      let agRes = null;

      if (showUp) {
        upRes = drawTrack(agent.upstreamFlow, 32, "LAYER A · UPSTREAM WORKFLOW", "var(--accent-blue)", "U");
        svgBody += upRes.markup;
      }
      if (showAg) {
        const yAg = showUp ? 198 : 32;
        agRes = drawTrack(agent.agpkgFlow, yAg, "LAYER B · AGPKG ISOLATION OVERLAY", "var(--accent-verify)", "A");
        svgBody += agRes.markup;
      }

      if (showUp && showAg && upRes && agRes) {
        const n = Math.min(upRes.centers.length, agRes.centers.length);
        for (let i = 0; i < n; i++) {
          const u = upRes.centers[i];
          const a = agRes.centers[i];
          const isCur = i === Math.min(wfStep, n - 1);
          svgBody += `<line x1="${u.cx}" y1="${u.bottom + 2}" x2="${a.cx}" y2="${a.top - 16}" stroke="${isCur ? "var(--accent-blue)" : "var(--border-strong)"}" stroke-width="${isCur ? 1.8 : 1.1}" stroke-dasharray="3 3" opacity="${isCur ? 0.95 : 0.45}"/>`;
        }
        svgBody += `
          <rect x="24" y="142" width="840" height="24" rx="4" fill="var(--svg-bg)" stroke="var(--border)" />
          <text x="444" y="158" text-anchor="middle" fill="var(--ink-muted)" font-size="10.5" font-weight="600" font-family="monospace">
            agpkg.toml + upstream.lock  ⇄  private env  ⇄  isolated worktree  ⇄  host SHA-256 verify
          </text>`;
      }

      host.innerHTML = `<svg viewBox="0 0 888 ${svgH}" role="img" aria-label="${escapeHtml(agent.name)} dual-layer workflow">${svgBody}</svg>`;
    }

    const bindStepTriggers = (container) => {
      if (!container) return;
      $$("[data-wf-step]", container).forEach((el) => {
        const activate = () => {
          wfStep = Number(el.dataset.wfStep);
          updateWfNarration(agent);
          renderWorkflowViews(agent);
        };
        el.addEventListener("click", activate);
        el.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            activate();
          }
        });
      });
    };
    bindStepTriggers(host);
    bindStepTriggers(mobileHost);
  }

  function updateWfNarration(agent) {
    const total = maxWfSteps(agent);
    const uIdx = Math.min(wfStep, agent.upstreamFlow.length - 1);
    const aIdx = Math.min(wfStep, agent.agpkgFlow.length - 1);
    const u = agent.upstreamFlow[uIdx];
    const a = agent.agpkgFlow[aIdx];

    if (wfMode === "upstream") {
      $("#wfStepTitle").textContent = `Upstream U${uIdx + 1} · ${u.title}`;
      $("#wfStepDesc").textContent = u.desc;
    } else if (wfMode === "agpkg") {
      $("#wfStepTitle").textContent = `agpkg A${aIdx + 1} · ${a.title}`;
      $("#wfStepDesc").textContent = a.desc;
    } else {
      $("#wfStepTitle").textContent = `Stage ${wfStep + 1} · ${u.title} ⇄ ${a.title}`;
      $("#wfStepDesc").textContent = `Upstream: ${u.desc} — agpkg: ${a.desc}`;
    }
    $("#wfStepCounter").textContent = `${wfStep + 1} / ${total}`;
  }

  function renderStudioDetails(agent) {
    $("#studioName").textContent = agent.name;
    $("#studioTier").textContent = agent.tier;
    $("#studioCoord").textContent = agent.coord + (agent.parent ? ` (derived from ${agent.parent})` : "");
    $("#studioSummary").textContent = agent.summary;
    $("#studioWhyAgpkg").textContent = agent.whyAgpkg;
    $("#studioBenchmark").textContent = agent.benchmarkNote;

    $("#studioUpstreamLinkWrap").innerHTML = agent.upstreamRepo
      ? `<a class="ctrl-btn" href="${escapeHtml(agent.upstreamRepo)}" target="_blank" rel="noopener">Upstream source ↗</a>`
      : `<span class="scope-note mono">Built-in local</span>`;

    const pinHtml =
      agent.upstreamRef && agent.upstreamRepo
        ? `<a href="${escapeHtml(agent.upstreamRepo)}/commit/${escapeHtml(agent.upstreamRef)}" target="_blank" rel="noopener" title="${escapeHtml(agent.upstreamRef)}">${escapeHtml(agent.upstreamRef.slice(0, 10))} ↗</a>`
        : "Local";

    const metaRows = [
      ["Source", escapeHtml(agent.upstreamRepo ? agent.upstreamRepo.replace("https://github.com/", "") : "Built-in local")],
      ["Pinned revision", pinHtml],
      ["Workspace", escapeHtml(agent.workspaceMode)],
      ["Tools / MCP", escapeHtml(agent.mcp.length ? agent.mcp.join(", ") : agent.shims.length ? `shims: ${agent.shims.join(", ")}` : "0 external deps")],
    ];
    $("#studioMetaGrid").innerHTML = metaRows.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("");

    const pkgDir =
      agent.kindGroup === "tool"
        ? `tools/${agent.shortName}`
        : agent.parent
          ? `recipes/derivatives/${agent.shortName}`
          : `recipes/${agent.shortName}`;
    const envCmd = agent.upstreamRepo
      ? `agpkg install ${agent.shortName}\nagpkg env inspect ${agent.shortName} --json\n`
      : "";
    const taskStr = agent.sampleTask || "Describe your repository task";

    let runCmd = "";
    if (agent.kindGroup === "tool") {
      runCmd = `agpkg project init --target . -t ${pkgDir} && agpkg sync --target . --json`;
    } else if (agent.readonlyOnly) {
      runCmd = `agpkg run ${agent.coord} --target . --task "${taskStr}"\n# Read-only package: produces report only (no host patch to apply)`;
    } else {
      runCmd = `agpkg run ${agent.coord} --target . --task "${taskStr}"\n# After inspecting the printed run_id:\n# agpkg apply "$RUN_ID" --check && agpkg apply "$RUN_ID" --branch feat/${agent.shortName}`;
    }
    $("#studioCmdCode").textContent = envCmd + runCmd;

    $("#studioRolesTable").innerHTML = `
      <thead>
        <tr>
          <th>Phase / Role</th>
          <th>Runner</th>
          <th>Read-only / Hidden</th>
          <th>Responsibility</th>
        </tr>
      </thead>
      <tbody>
        ${agent.roles
          .map((r) => {
            const bounds =
              [
                r.ro.length ? `RO: ${r.ro.join(", ")}` : "",
                r.hidden.length ? `Hidden: ${r.hidden.join(", ")}` : "",
                r.skills > 0 ? `${r.skills} skill cards` : "",
              ]
                .filter(Boolean)
                .join(" · ") || (r.readonly ? "Read-only" : "Isolated worktree");
            return `
              <tr>
                <td class="mono"><strong>P${r.phase} · @${escapeHtml(r.id)}</strong></td>
                <td class="mono">${escapeHtml(r.runner)}</td>
                <td class="mono">${escapeHtml(bounds)}</td>
                <td>${escapeHtml(r.desc)}</td>
              </tr>`;
          })
          .join("")}
      </tbody>`;

    renderWorkflowViews(agent);
    updateWfNarration(agent);
  }

  function selectAgent(id, scrollToStudio, updateHash = true) {
    if (!DATA.agents.some((a) => a.id === id)) return;
    selectedAgentId = id;
    wfStep = 0;
    if (scrollToStudio && filterQuery) {
      filterQuery = "";
      if (pkgFilterInput) pkgFilterInput.value = "";
    }
    renderPkgTree();
    if (mobilePkgSelect) mobilePkgSelect.value = id;
    renderStudioDetails(getCurrentAgent());
    if (updateHash) {
      try {
        if (history.replaceState) history.replaceState(null, "", `#pkg=${encodeURIComponent(id)}`);
      } catch {
        // ignore history errors
      }
    }
    if (scrollToStudio) {
      $("#packages").scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
    }
  }

  if (pkgFilterInput) {
    pkgFilterInput.addEventListener("input", () => {
      filterQuery = pkgFilterInput.value;
      renderPkgTree();
    });
  }
  if (mobilePkgSelect) {
    mobilePkgSelect.addEventListener("change", () => selectAgent(mobilePkgSelect.value, false));
  }

  $$("#pkgDetailTabs [data-pkg-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      pkgDetailTab = btn.dataset.pkgTab || "workflow";
      $$("#pkgDetailTabs [data-pkg-tab]").forEach((b) => {
        const active = b === btn;
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", String(active));
      });
      $$("[data-pkg-pane]").forEach((p) => p.classList.toggle("active", p.dataset.pkgPane === pkgDetailTab));
      if (wfToolbarControls) wfToolbarControls.style.display = pkgDetailTab === "workflow" ? "flex" : "none";
    });
  });

  $$("#wfViewModeGroup [data-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$("#wfViewModeGroup [data-mode]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      wfMode = btn.dataset.mode || "dual";
      wfStep = 0;
      const agent = getCurrentAgent();
      renderWorkflowViews(agent);
      updateWfNarration(agent);
    });
  });

  const wfStepBtn = $("#wfStepBtn");
  const wfResetBtn = $("#wfResetBtn");
  if (wfStepBtn) {
    wfStepBtn.addEventListener("click", () => {
      const agent = getCurrentAgent();
      wfStep = (wfStep + 1) % maxWfSteps(agent);
      renderWorkflowViews(agent);
      updateWfNarration(agent);
    });
  }
  if (wfResetBtn) {
    wfResetBtn.addEventListener("click", () => {
      wfStep = 0;
      const agent = getCurrentAgent();
      renderWorkflowViews(agent);
      updateWfNarration(agent);
    });
  }

  const syncFromPkgHash = (scroll) => {
    if (window.location.hash.startsWith("#pkg=")) {
      const req = decodeURIComponent(window.location.hash.slice(5));
      if (DATA.agents.some((a) => a.id === req)) {
        selectAgent(req, scroll, false);
        return true;
      }
    }
    return false;
  };

  renderMobileSelect();
  renderPkgTree();
  if (!syncFromPkgHash(true)) {
    renderStudioDetails(getCurrentAgent());
  }
  window.addEventListener("hashchange", () => {
    if (window.location.hash === "#launch-demo") openVideoModal();
    else syncFromPkgHash(true);
  });

  // ---------- 12. Chapter 6: Quickstart Tab Switcher ----------
  const qsTabs = $("#qsModeTabs");
  const qsCopyBtn = $("#qsCopyBtn");
  if (qsTabs) {
    $$("[data-qs-tab]", qsTabs).forEach((btn) => {
      btn.addEventListener("click", () => {
        const tab = btn.dataset.qsTab || "terminal";
        $$("[data-qs-tab]", qsTabs).forEach((b) => {
          const active = b === btn;
          b.classList.toggle("active", active);
          b.setAttribute("aria-selected", String(active));
        });
        $$("[data-qs-pane]").forEach((p) => p.classList.toggle("active", p.dataset.qsPane === tab));
        if (qsCopyBtn) {
          const label = tab === "prompt" ? "Copy prompt" : "Copy setup & run";
          qsCopyBtn.setAttribute("data-copy-target", tab === "prompt" ? "onePromptCode" : "qsCliCopyPayload");
          qsCopyBtn.setAttribute("data-default-label", label);
          const pending = copyTimers.get(qsCopyBtn);
          if (pending) clearTimeout(pending);
          qsCopyBtn.textContent = label;
        }
      });
    });
  }

  // ---------- 13. Cmd+K Search Modal (Keyboard Arrow / Enter Navigation) ----------
  const jumpTo = (sel) => {
    const el = $(sel);
    if (el) el.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth" });
  };

  const searchItems = [
    ...DATA.agents.map((a) => ({
      title: a.name,
      tag: a.kindGroup === "tool" ? "Tool pack" : a.category,
      keywords: `${a.name} ${a.displayName || ""} ${a.shortName} ${a.coord} ${a.summary} ${a.packaging}`.toLowerCase(),
      action: () => selectAgent(a.id, true),
    })),
    { title: "Context-Isolation Trace (agpkg vs Direct vs Tamper)", tag: "How it works", keywords: "trace isolation context direct tamper exit 5 packaging how it works", action: () => jumpTo("#mental-model") },
    { title: "8/8 Table-1 4-Way Comparison & 300s Sensitivity", tag: "Benchmarks", keywords: "skill nano-coding plugin direct subagent comparison 4-way 300s sensitivity table-1", action: () => jumpTo("#skill-vs-subagent") },
    { title: "Full 6-Upstream Dataset, Radar & SVG Figures", tag: "Benchmarks", keywords: "benchmark 270 257 93 radar svg figures dataset", action: () => jumpTo("#evidence-appendix") },
    { title: "Execution Boundaries & SHA-256 Gate", tag: "Architecture", keywords: "architecture boundary host sandbox seatbelt bwrap sha256", action: () => jumpTo("#architecture") },
    { title: "FLOW.md Synchronized Runner", tag: "FLOW.md", keywords: "flow dev-ship-loop hook checkpoint rollback", action: () => jumpTo("#flow-algebra") },
    { title: "Terminal Steps & Start in 1 Prompt", tag: "Quickstart", keywords: "quickstart cli prompt install uv", action: () => jumpTo("#quickstart") },
    { title: "Watch 38s Walkthrough Video", tag: "Demo", keywords: "video demo walkthrough mp4", action: openVideoModal },
  ];

  let currentSearchHits = [];
  let selectedHitIdx = 0;

  function renderSearchHits(query) {
    const q = query.trim().toLowerCase();
    currentSearchHits = q
      ? searchItems.filter(
          (it) => it.keywords.includes(q) || it.title.toLowerCase().includes(q) || it.tag.toLowerCase().includes(q)
        )
      : searchItems.slice(0, 8);
    selectedHitIdx = 0;

    if (!searchResults) return;
    searchResults.innerHTML = currentSearchHits.length
      ? currentSearchHits
          .map(
            (h, idx) => `
          <button type="button" class="search-hit ${idx === 0 ? "is-selected" : ""}" data-hit-idx="${idx}" role="option" aria-selected="${idx === 0}">
            <span>${escapeHtml(h.title)}</span>
            <span class="search-hit-tag mono">${escapeHtml(h.tag)}</span>
          </button>`
          )
          .join("")
      : `<div style="padding:14px; color:var(--ink-muted); font-size:13px;">No matching packages or sections.</div>`;

    $$("[data-hit-idx]", searchResults).forEach((btn, i) => {
      btn.addEventListener("click", () => {
        closeAllModals(false);
        currentSearchHits[i].action();
      });
    });
  }

  function updateSearchSelection(nextIdx) {
    if (!currentSearchHits.length || !searchResults) return;
    selectedHitIdx = (nextIdx + currentSearchHits.length) % currentSearchHits.length;
    const btns = $$("[data-hit-idx]", searchResults);
    btns.forEach((b, i) => {
      const sel = i === selectedHitIdx;
      b.classList.toggle("is-selected", sel);
      b.setAttribute("aria-selected", String(sel));
      if (sel) b.scrollIntoView({ block: "nearest" });
    });
  }

  function openSearch() {
    if (!searchModal || !searchInput) return;
    lastFocusedEl = document.activeElement;
    setDrawerOpen(false);
    closeAllModals(false);
    searchModal.classList.add("open");
    syncModalScrollLock();
    searchInput.value = "";
    renderSearchHits("");
    setTimeout(() => searchInput.focus(), 16);
  }

  const openSearchBtn = $("#openSearchBtn");
  const mobileSearchBtn = $("#mobileSearchBtn");
  if (openSearchBtn) openSearchBtn.addEventListener("click", openSearch);
  if (mobileSearchBtn) mobileSearchBtn.addEventListener("click", openSearch);
  if (searchModal) {
    searchModal.addEventListener("click", (e) => {
      if (e.target === searchModal) closeAllModals(true);
    });
  }
  if (searchInput) {
    searchInput.addEventListener("input", () => renderSearchHits(searchInput.value));
    searchInput.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        updateSearchSelection(selectedHitIdx + 1);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        updateSearchSelection(selectedHitIdx - 1);
      } else if (e.key === "Enter" && currentSearchHits[selectedHitIdx]) {
        e.preventDefault();
        const hit = currentSearchHits[selectedHitIdx];
        closeAllModals(false);
        hit.action();
      }
    });
  }

  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if (searchModal && searchModal.classList.contains("open")) closeAllModals(true);
      else openSearch();
    } else if (e.key === "Escape") {
      closeAllModals(true);
      setDrawerOpen(false);
    }
  });

  // ---------- 14. Deterministic Topbar Scroll Spy (Clear on Hero) ----------
  const navLinks = $$(".desktop-nav .nav-link");
  const spySections = ["#overview", "#mental-model", "#benchmarks", "#architecture", "#packages", "#quickstart"]
    .map((sel) => $(sel))
    .filter(Boolean);

  function updateActiveNav() {
    if (!navLinks.length || !spySections.length) return;
    const probeY = 120;
    let currentId = "#overview";
    for (const sec of spySections) {
      const rect = sec.getBoundingClientRect();
      if (rect.top <= probeY) {
        currentId = "#" + sec.id;
      }
    }
    // Near bottom of page, activate Quickstart cleanly
    if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 24) {
      currentId = "#quickstart";
    }
    navLinks.forEach((a) => {
      const isMatch = currentId !== "#overview" && a.getAttribute("href") === currentId;
      a.classList.toggle("active", isMatch);
    });
  }

  window.addEventListener("scroll", updateActiveNav, { passive: true });
  window.addEventListener("resize", updateActiveNav, { passive: true });
  updateActiveNav();
})();
