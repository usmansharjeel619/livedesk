// Poltermouse Chrome Content Script — 3ms DOM grounding & direct interaction.
(() => {
  if (window.__poltermouseContentLoaded) return;
  window.__poltermouseContentLoaded = true;
  const elMap = new Map();

  const SELECTOR = [
    "button",
    "a[href]",
    "input:not([type='hidden'])",
    "select",
    "textarea",
    "[role='button']",
    "[role='tab']",
    "[role='checkbox']",
    "[role='radio']",
    "[role='textbox']",
    "[role='combobox']",
    "[role='menuitem']",
    "[role='option']",
    "[onclick]",
    "summary"
  ].join(",");

  function isVisible(el) {
    if (!el || !el.isConnected) return false;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" || parseFloat(style.opacity) === 0) {
      return false;
    }
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    if (r.bottom < -40 || r.top > window.innerHeight + 200) return false;
    return true;
  }

  function cleanText(s) {
    return String(s || "").replace(/\s+/g, " ").trim();
  }

  function getLabel(el) {
    const aria = cleanText(el.getAttribute("aria-label"));
    if (aria) return aria;
    if (el.id) {
      const lab = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lab) {
        const t = cleanText(lab.innerText);
        if (t) return t;
      }
    }
    const parentLabel = el.closest("label");
    if (parentLabel) {
      const t = cleanText(parentLabel.innerText);
      if (t) return t;
    }
    const prev = el.previousElementSibling;
    if (prev && prev.tagName === "LABEL") {
      const t = cleanText(prev.innerText);
      if (t) return t;
    }
    if (el.placeholder) return cleanText(el.placeholder);
    const txt = cleanText(el.innerText || el.value || el.title || el.name);
    if (txt) {
      // Disambiguate repeated buttons like "+ Add" with row context (e.g. product title in same item row)
      if (txt.length <= 14 && el.parentElement) {
        const row = el.closest("tr, .item, li, [role='row']") || el.parentElement;
        if (row && row !== document.body) {
          const rtxt = cleanText(row.innerText).replace(txt, "").trim();
          if (rtxt && rtxt.length <= 54) {
            return `${txt} (${rtxt})`;
          }
        }
      }
      return txt;
    }
    return "";
  }

  function getRole(el) {
    const r = el.getAttribute("role");
    if (r) return r;
    const tag = el.tagName.toLowerCase();
    if (tag === "input") {
      const t = (el.type || "text").toLowerCase();
      if (t === "checkbox" || t === "radio" || t === "submit" || t === "button") return t;
      return "input";
    }
    if (tag === "a") return "link";
    return tag;
  }

  function buildSnapshot(maxElements = 80, maxText = 1800) {
    elMap.clear();
    const nodes = Array.from(document.querySelectorAll(SELECTOR));
    const elements = [];
    let nextId = 1;

    for (const el of nodes) {
      if (elements.length >= maxElements) break;
      if (!isVisible(el)) continue;
      const r = el.getBoundingClientRect();
      const role = getRole(el);
      const label = getLabel(el).slice(0, 72);
      const id = nextId++;
      elMap.set(id, el);

      const entry = {
        id,
        role,
        label,
        rect: [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)],
      };
      if (role === "checkbox" || role === "radio") {
        entry.checked = Boolean(el.checked);
      } else if (el.getAttribute("aria-checked") !== null) {
        entry.checked = el.getAttribute("aria-checked") === "true";
      }
      if (el.classList && (el.classList.contains("active") || el.getAttribute("aria-selected") === "true")) {
        entry.active = true;
      }
      if (el.tagName === "INPUT" && role === "input") {
        entry.value = String(el.value || "").slice(0, 64);
      } else if (el.tagName === "TEXTAREA") {
        entry.value = String(el.value || "").slice(0, 64);
      } else if (el.tagName === "SELECT") {
        entry.value = el.options[el.selectedIndex] ? cleanText(el.options[el.selectedIndex].text) : el.value;
        entry.options = Array.from(el.options).slice(0, 14).map((o) => cleanText(o.text));
      }
      elements.push(entry);
    }

    // Detect canvas-heavy / visual-only pages (games, maps, diagrams) so vision stays active!
    let canvasArea = 0;
    for (const c of document.querySelectorAll("canvas, svg")) {
      const cr = c.getBoundingClientRect();
      if (cr.width > 120 && cr.height > 120) canvasArea += cr.width * cr.height;
    }
    const vpArea = Math.max(1, window.innerWidth * window.innerHeight);
    const canvasHeavy = canvasArea / vpArea > 0.22;

    const visibleText = cleanText(document.body ? document.body.innerText : "").slice(0, maxText);
    return {
      ok: true,
      data: {
        url: window.location.href,
        title: document.title || "",
        scroll_y: Math.round(window.scrollY),
        scroll_h: Math.round(document.documentElement.scrollHeight || 0),
        canvas_heavy: canvasHeavy,
        elements,
        visible_text: visibleText,
      },
    };
  }

  function setNativeValue(el, value) {
    const proto = el.tagName === "TEXTAREA"
      ? window.HTMLTextAreaElement.prototype
      : window.HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, "value");
    if (desc && desc.set) {
      desc.set.call(el, value);
    } else {
      el.value = value;
    }
  }

  function doClick(id) {
    const el = elMap.get(Number(id));
    if (!el || !el.isConnected) return { ok: false, error: `Element [${id}] not found (take fresh snapshot)` };
    el.scrollIntoView({ block: "nearest", inline: "nearest" });
    try { el.focus(); } catch (_e) {}
    el.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true, cancelable: true }));
    el.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
    el.dispatchEvent(new MouseEvent("mouseup", { bubbles: true, cancelable: true }));
    el.click();
    const role = getRole(el);
    const extra = (role === "checkbox" || role === "radio") ? ` checked=${Boolean(el.checked)}` : "";
    return { ok: true, detail: `clicked [${id}] ${role} "${getLabel(el).slice(0, 36)}"${extra}` };
  }

  function doFill(id, text, enter) {
    const el = elMap.get(Number(id));
    if (!el || !el.isConnected) return { ok: false, error: `Element [${id}] not found` };
    el.scrollIntoView({ block: "nearest", inline: "nearest" });
    el.focus();
    setNativeValue(el, String(text ?? ""));
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    if (enter) {
      el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, bubbles: true }));
      el.dispatchEvent(new KeyboardEvent("keypress", { key: "Enter", code: "Enter", keyCode: 13, bubbles: true }));
      el.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", code: "Enter", keyCode: 13, bubbles: true }));
      if (el.form && typeof el.form.requestSubmit === "function") {
        try { el.form.requestSubmit(); } catch (_e) {}
      }
    }
    return { ok: true, detail: `filled [${id}] with ${JSON.stringify(String(text ?? "").slice(0, 32))}` };
  }

  function doSelect(id, option) {
    const el = elMap.get(Number(id));
    if (!el || !el.isConnected || el.tagName !== "SELECT") {
      return { ok: false, error: `Select element [${id}] not found` };
    }
    const want = cleanText(option).toLowerCase();
    const opts = Array.from(el.options);
    let idx = opts.findIndex((o) => cleanText(o.text).toLowerCase() === want || cleanText(o.value).toLowerCase() === want);
    if (idx < 0) {
      idx = opts.findIndex((o) => cleanText(o.text).toLowerCase().includes(want) || cleanText(o.value).toLowerCase().includes(want));
    }
    if (idx < 0) {
      return { ok: false, error: `Option "${option}" not found in [${id}]` };
    }
    el.selectedIndex = idx;
    el.value = opts[idx].value;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    return { ok: true, detail: `selected "${cleanText(opts[idx].text)}" in [${id}]` };
  }

  function doRead(selector) {
    if (selector) {
      const node = document.querySelector(selector);
      if (!node) return { ok: false, error: `Selector not found: ${selector}` };
      return { ok: true, text: cleanText(node.innerText || node.textContent || "") };
    }
    return { ok: true, text: cleanText(document.body ? document.body.innerText : "") };
  }

  window.__poltermouseDOM = {
    snapshot: buildSnapshot,
    click: doClick,
    fill: doFill,
    select: doSelect,
    read: doRead,
  };

  if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.onMessage) {
    chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
      try {
        const { op, params } = msg || {};
        if (op === "snapshot") sendResponse(buildSnapshot(params?.max_elements, params?.max_text));
        else if (op === "click") sendResponse(doClick(params?.id));
        else if (op === "fill") sendResponse(doFill(params?.id, params?.text, params?.enter));
        else if (op === "select") sendResponse(doSelect(params?.id, params?.option));
        else if (op === "read") sendResponse(doRead(params?.selector));
        else sendResponse({ ok: false, error: `Unknown op: ${op}` });
      } catch (e) {
        sendResponse({ ok: false, error: String(e) });
      }
      return true;
    });
  }
})();
