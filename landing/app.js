/* AI Local Bench landing page interactions. No dependencies, no build step. */
(function () {
  "use strict";

  /* ---------- Benchmark suite tabs ---------- */
  function initTabs() {
    var tabs = Array.prototype.slice.call(document.querySelectorAll('[role="tab"]'));
    if (!tabs.length) return;

    function activate(tab, moveFocus) {
      tabs.forEach(function (item) {
        var selected = item === tab;
        item.classList.toggle("is-active", selected);
        item.setAttribute("aria-selected", selected ? "true" : "false");
        item.tabIndex = selected ? 0 : -1;
        var panel = document.getElementById(item.getAttribute("aria-controls"));
        if (panel) panel.hidden = !selected;
      });
      if (moveFocus) tab.focus();
    }

    tabs.forEach(function (tab, index) {
      tab.addEventListener("click", function () { activate(tab, false); });
      tab.addEventListener("keydown", function (event) {
        var nextIndex = null;
        if (event.key === "ArrowRight") nextIndex = (index + 1) % tabs.length;
        if (event.key === "ArrowLeft") nextIndex = (index - 1 + tabs.length) % tabs.length;
        if (event.key === "Home") nextIndex = 0;
        if (event.key === "End") nextIndex = tabs.length - 1;
        if (nextIndex !== null) {
          event.preventDefault();
          activate(tabs[nextIndex], true);
        }
      });
    });
  }

  /* ---------- Copy buttons ---------- */
  function initCopyButtons() {
    function fallbackCopy(text) {
      var area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      var ok = false;
      try { ok = document.execCommand("copy"); } catch (error) { ok = false; }
      document.body.removeChild(area);
      return ok;
    }

    var status = document.getElementById("copy-status");
    function announce(message) {
      if (status) status.textContent = message;
    }
    function selectText(target) {
      var range = document.createRange();
      range.selectNodeContents(target);
      var selection = window.getSelection();
      if (!selection) return;
      selection.removeAllRanges();
      selection.addRange(range);
    }
    function labelButton(button, text, copied, delay) {
      if (button._copyTimer) window.clearTimeout(button._copyTimer);
      button.textContent = text;
      button.classList.toggle("is-copied", Boolean(copied));
      button._copyTimer = window.setTimeout(function () {
        button.textContent = "Copy";
        button.classList.remove("is-copied");
        button._copyTimer = null;
      }, delay);
    }

    document.querySelectorAll("[data-copy-target]").forEach(function (button) {
      button.addEventListener("click", function () {
        var target = document.getElementById(button.getAttribute("data-copy-target"));
        if (!target) return;
        var text = target.textContent.trim();
        var done = function (ok) {
          if (!ok) {
            labelButton(button, "Select text", false, 3000);
            selectText(target);
            announce("Copy failed. The command is selected; press Ctrl+C to copy it.");
            return;
          }
          labelButton(button, "Copied", true, 1600);
          announce("Copied to clipboard.");
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(fallbackCopy(text)); });
        } else {
          done(fallbackCopy(text));
        }
      });
    });
  }

  /* ---------- Hardware-fit estimator ---------- */
  var PROFILES = [
    { name: "2B-4B Q4_K_M", size: 2.6, note: "Light, fast, and usually safe for tool calls." },
    { name: "7B-9B Q4_K_M", size: 5.4, note: "The common sweet spot for coding and analysis." },
    { name: "12B Q4_0", size: 7.2, note: "Stronger reasoning with a modest memory step up." },
    { name: "35B MoE", size: 21.0, note: "Mixture of experts at a Q4 estimate; large total weights need a wide memory budget." }
  ];

  function initEstimator() {
    var vramGroup = document.getElementById("vram-options");
    var ramGroup = document.getElementById("ram-options");
    var results = document.getElementById("fit-results");
    var readout = document.getElementById("budget-readout");
    if (!vramGroup || !ramGroup || !results || !readout) return;

    var state = { vram: 12, ram: 32 };

    function bind(group, key) {
      group.querySelectorAll(".option").forEach(function (button) {
        button.addEventListener("click", function () {
          state[key] = Number(button.getAttribute("data-value"));
          group.querySelectorAll(".option").forEach(function (item) {
            var selected = item === button;
            item.classList.toggle("is-selected", selected);
            item.setAttribute("aria-pressed", selected ? "true" : "false");
          });
          render();
        });
      });
    }

    function render() {
      var gpuTarget = state.vram * 0.85;
      var ramUsable = state.ram * 0.60;
      var combined = gpuTarget + ramUsable;

      readout.innerHTML =
        "<div><span>GPU target (85%)</span><b>" + gpuTarget.toFixed(1) + " GB</b></div>" +
        "<div><span>RAM usable (60%)</span><b>" + ramUsable.toFixed(1) + " GB</b></div>" +
        "<div><span>Combined budget</span><b>" + combined.toFixed(1) + " GB</b></div>";

      results.innerHTML = PROFILES.map(function (profile) {
        var size = profile.size;
        var tier, label, cssClass, reason;
        if (size <= gpuTarget) {
          tier = "full";
          label = "Full GPU Fit";
          cssClass = "full";
          reason = size.toFixed(1) + " GB fits inside the " + gpuTarget.toFixed(1) + " GB GPU target with headroom for context. No offload expected.";
        } else if (size <= combined) {
          tier = "hybrid";
          label = "Hybrid";
          cssClass = "hybrid";
          reason = "Above the " + gpuTarget.toFixed(1) + " GB GPU target, but within the " + combined.toFixed(1) + " GB combined budget. Expect some layers offloaded to RAM.";
        } else {
          tier = "large";
          label = "Too Large";
          cssClass = "large";
          reason = "Needs about " + size.toFixed(1) + " GB but only " + combined.toFixed(1) + " GB is usable across GPU and RAM with reserve applied.";
        }
        var budget = tier === "full" ? gpuTarget : combined;
        var width = tier === "large" ? 100 : Math.max(4, Math.min(100, Math.round((size / budget) * 100)));
        return '<article class="fit-card">' +
          '<div class="fit-card-head"><div><h3>' + profile.name + '</h3>' +
          '<div class="fit-size">GGUF estimate · ~' + size.toFixed(1) + " GB</div></div>" +
          '<span class="badge badge-' + cssClass + '">' + label + '</span></div>' +
          '<div class="meter" aria-hidden="true"><div class="meter-fill ' + cssClass + '" style="width:' + width + '%"></div></div>' +
          '<p class="fit-reason">' + reason + '</p>' +
          '<p class="fit-reason fit-note">' + profile.note + '</p>' +
          '</article>';
      }).join("");
    }

    bind(vramGroup, "vram");
    bind(ramGroup, "ram");
    render();
  }

  /* ---------- Mobile navigation ---------- */
  function initNav() {
    var toggle = document.querySelector(".nav-toggle");
    var nav = document.getElementById("primary-nav");
    if (!toggle || !nav) return;
    function closeMenu(restoreFocus) {
      if (!nav.classList.contains("is-open")) return;
      nav.classList.remove("is-open");
      toggle.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-label", "Open navigation menu");
      if (restoreFocus) toggle.focus();
    }
    toggle.addEventListener("click", function () {
      var open = nav.classList.toggle("is-open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      toggle.setAttribute("aria-label", open ? "Close navigation menu" : "Open navigation menu");
    });
    nav.querySelectorAll("a").forEach(function (link) {
      link.addEventListener("click", function () { closeMenu(false); });
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") closeMenu(true);
    });
    document.addEventListener("click", function (event) {
      if (event.target && event.target.closest && event.target.closest(".site-header")) return;
      closeMenu(false);
    });
  }

  /* ---------- Subtle entrance reveal ---------- */
  function initReveal() {
    if (!("IntersectionObserver" in window) || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    var targets = Array.prototype.slice.call(document.querySelectorAll(".section-head, .task-card, .fit-card, .pillar-card, .hero-terminal"));
    if (!targets.length) return;
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-visible");
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12, rootMargin: "0px 0px -40px 0px" });
    targets.forEach(function (element) {
      element.classList.add("reveal");
      observer.observe(element);
    });
  }

  var year = document.getElementById("year");
  if (year) year.textContent = String(new Date().getFullYear());

  initTabs();
  initCopyButtons();
  initEstimator();
  initNav();
  initReveal();
})();
