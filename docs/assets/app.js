/* 吉大通知速览 —— 前端
   数据：data/index.js（轻量索引，首屏）+ data/days/<日期>.js（按天懒加载）
   搜索：data/search_index.js（首次搜索时加载，纯本地 BM25）
   无任何模型接口、密钥或第三方请求。 */
(function () {
  "use strict";

  var INDEX = window.__JLU_INDEX__ || { days: [], audiences: [], audience_counts: {} };
  var DAYS = (INDEX.days || []).slice();
  var AUD_ORDER = INDEX.audiences || ["本科生", "研究生", "博士生", "教师"];
  var AUD_COLOR = { "本科生": "ug", "研究生": "grad", "博士生": "phd", "教师": "teacher" };
  var AUD_SHORT = { "本科生": "本科", "研究生": "研究生", "博士生": "博士", "教师": "教师" };
  var WEEK = ["日", "一", "二", "三", "四", "五", "六"];

  var byDate = {};
  DAYS.forEach(function (d) { byDate[d.date] = d; });

  var state = { date: "", q: "", aud: "", cat: "", n: "", loading: false };
  var currentDay = null;
  var fullTextMap = {};
  var dayCache = {};
  var loadSeq = 0;
  var calMonth = "";
  var calCollapsed = false;
  var SEARCH = null, searchPromise = null, searchError = "";
  var SUPPRESS_HASH = false;
  var toastTimer = null;
  var shareCtx = null;

  var $ = function (id) { return document.getElementById(id); };

  /* ---------------- 工具 ---------------- */
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function pad(n) { return n < 10 ? "0" + n : "" + n; }
  function todayISO() {
    var d = new Date();
    return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
  }
  function parseISO(iso) {
    var p = String(iso || "").slice(0, 10).split("-");
    return new Date(+p[0], +p[1] - 1, +p[2]);
  }
  function isoOf(d) { return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }
  function monthOf(iso) { return String(iso || "").slice(0, 7); }
  function shiftMonth(ym, delta) {
    var p = ym.split("-");
    var d = new Date(+p[0], +p[1] - 1 + delta, 1);
    return d.getFullYear() + "-" + pad(d.getMonth() + 1);
  }
  function cnDate(iso) {
    var p = String(iso || "").split("-");
    return p[1] ? (+p[1]) + "月" + (+p[2]) + "日" : "";
  }
  function cnWeek(iso) {
    return "星期" + WEEK[parseISO(iso).getDay()];
  }
  function shortPublished(s) {
    var m = /(\d{4})-(\d{2})-(\d{2})(?:\s+(\d{2}):(\d{2}))?/.exec(s || "");
    if (!m) return "";
    return m[2] + "-" + m[3] + (m[4] ? " " + m[4] + ":" + m[5] : "");
  }
  function shortDT(iso) {
    var m = /(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso || "");
    if (!m) return "";
    return m[2] + "-" + m[3] + (m[4] === "00" && m[5] === "00" ? "" : " " + m[4] + ":" + m[5]);
  }
  function dueOf(kt) {
    if (!kt || !kt.iso) return null;
    var target = parseISO(kt.iso);
    var now = new Date();
    var today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    var diff = Math.round((target - today) / 86400000);
    var text = shortDT(kt.iso);
    var count = "";
    if (diff === 0) count = "今天";
    else if (diff === 1) count = "明天";
    else if (diff > 1) count = diff + " 天后";
    var cls = diff >= 0 && diff <= 2 ? "hot" : (diff >= 3 && diff <= 7 ? "warm" : "");
    return { text: text, count: count, diff: diff, cls: cls, label: kt.label || "时间" };
  }
  function audWeight(n) {
    var a = n.audiences || [];
    if (a.indexOf("本科生") >= 0) return 0;
    if (a.indexOf("研究生") >= 0 || a.indexOf("博士生") >= 0) return 1;
    return 2;
  }
  function rankDigest(list) {
    return list.slice().sort(function (a, b) {
      var wa = audWeight(a), wb = audWeight(b);
      if (wa !== wb) return wa - wb;
      var ka = a.key_time, kb = b.key_time;
      var ra = ka ? ka.rank : 3, rb = kb ? kb.rank : 3;
      if (ra !== rb) return ra - rb;
      var ia = ka ? ka.iso : "9999", ib = kb ? kb.iso : "9999";
      if (ia !== ib) return ia < ib ? -1 : 1;
      return String(a.published_at || "").localeCompare(String(b.published_at || ""));
    });
  }
  function latestNonEmpty() {
    for (var i = 0; i < DAYS.length; i++) {
      if (DAYS[i].relevant_count > 0) return DAYS[i];
    }
    return DAYS[0] || null;
  }
  function audTags(auds, limit) {
    var list = (auds || []).slice(0, limit || 2);
    var html = list.map(function (a) {
      return '<span class="aud-dot aud-' + (AUD_COLOR[a] || "ug") + '">' + esc(AUD_SHORT[a] || a) + "</span>";
    }).join("");
    if ((auds || []).length > list.length) {
      html += '<span class="aud-dot">+' + ((auds || []).length - list.length) + "</span>";
    }
    return html;
  }
  function toast(msg) {
    var el = $("toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.classList.remove("show"); }, 2600);
  }
  function isLocalPreview() {
    return location.protocol === "file:" ||
      /^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname);
  }
  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).then(function () { return true; }).catch(fallback);
    }
    return Promise.resolve(fallback());
    function fallback() {
      try {
        var ta = document.createElement("textarea");
        ta.value = text;
        ta.setAttribute("readonly", "");
        ta.style.cssText = "position:fixed;left:-9999px;top:0";
        document.body.appendChild(ta);
        ta.select();
        var ok = document.execCommand("copy");
        document.body.removeChild(ta);
        return ok;
      } catch (e) { return false; }
    }
  }
  function copyAndTell(text, okMsg) {
    copyText(text).then(function (ok) {
      if (!ok) { toast("复制失败，请手动长按选择文字"); return; }
      if (isLocalPreview()) {
        toast("已复制。当前是本地预览地址，别人打不开；部署到线上后才是可分享链接");
      } else {
        toast(okMsg || "已复制");
      }
    });
  }
  function pageBase() {
    return location.href.split("#")[0];
  }
  function assetVersion() {
    var g = String(INDEX.generated_at || "").replace(/[^0-9]/g, "").slice(0, 14);
    return /^https?:/.test(location.protocol) && g ? "?v=" + g : "";
  }
  function linkFor(date, id) {
    return pageBase() + "#date=" + date + (id ? "&n=" + encodeURIComponent(id) : "");
  }

  /* ---------------- 索引里的当日条目 ---------------- */
  function entryOf(date) { return byDate[date] || null; }

  function renderHero() {
    var el = $("hero");
    var entry = entryOf(state.date);
    var day = currentDay && currentDay.date === state.date ? currentDay : null;
    var today = todayISO();
    var latest = latestNonEmpty();

    if (!entry && !day) {
      el.innerHTML = '<div class="hero-empty"><div class="big">没有找到这一天的数据</div>' +
        '<p>可以选择日历里有数字的日期，或回到最近一期。</p>' +
        (latest ? '<button type="button" data-goto="' + latest.date + '">看最近一期</button>' : "") + "</div>";
      bindHero();
      return;
    }
    var rel = day ? day.relevant_count : entry.relevant_count;
    var scanned = day ? day.total_scanned : entry.total_scanned;

    var html = '<div class="hero-top"><div class="hero-date">' +
      '<button class="hero-nav" type="button" data-step="1" aria-label="上一条有通知的日期">‹</button>' +
      "<span>" + (state.date === today ? '<span class="hero-dow">今天</span>' : "") +
      "<b>" + esc(cnDate(state.date)) + "</b>" +
      '<span class="hero-year">' + esc(state.date.slice(0, 4)) + '</span>' +
      '<span class="hero-week">' + esc(cnWeek(state.date)) + '</span></span>' +
      '<button class="hero-nav" type="button" data-step="-1" aria-label="下一条有通知的日期">›</button>' +
      "</div>" +
      '<div class="hero-count"><b>' + rel + '</b><span>条</span><em>扫描 ' + scanned + " 条</em></div></div>";

    // 今天没更新时，明确说明当前展示的是哪一期
    if (rel === 0) {
      html += '<div class="hero-empty"><div class="big">这一天没有新通知</div>' +
        '<p>' + (state.date === today ? "今天 OA 还没有发布新通知。" : "该日期没有收录到通知。") + "</p>" +
        (latest && latest.date !== state.date
          ? '<button type="button" data-goto="' + latest.date + '">看最近一期（' + esc(cnDate(latest.date)) + "）</button>"
          : "") + "</div>";
      el.innerHTML = html;
      bindHero();
      return;
    }
    if (state.date !== today && latest && latest.date === state.date) {
      html += '<div class="hero-banner">今天（' + esc(cnDate(today)) + '）暂无新通知，以下是最近一期</div>';
    }

    // 近 3 天（含今天）截止提醒：全局事件索引按当前日期动态过滤
    var today0 = todayISO();
    var endDay = isoOf(new Date(parseISO(today0).getTime() + 3 * 86400000));
    var events = (INDEX.events || []).filter(function (e) {
      if (!e.iso) return false;
      var day = e.iso.slice(0, 10);
      if (day < today0 || day > endDay) return false;
      if (state.aud && (e.audiences || []).indexOf(state.aud) < 0) return false;
      return true;
    });
    events.sort(function (a, b) { return a.iso < b.iso ? -1 : (a.iso > b.iso ? 1 : 0); });

    html += '<div class="hero-label">' +
      (state.aud ? esc(state.aud) + " · 近 3 天截止" : "近 3 天截止提醒") + "</div>";
    if (!events.length) {
      html += '<div class="hero-no-due">近 3 天没有截止事项' +
        (state.aud ? "（" + esc(state.aud) + "）" : "") + "。</div>";
    } else {
      html += '<ol class="hero-list">';
      events.forEach(function (e, i) {
        var due = dueOf({ iso: e.iso, label: e.label || "截止" });
        html += '<li><a class="hero-item" href="#date=' + esc(e.date) + '&n=' +
          encodeURIComponent(e.id) + '" data-n="' + esc(e.id) + '" data-date="' + esc(e.date) +
          '" title="' + esc((e.label || "截止") + " " + (e.text || "")) + '">' +
          '<span class="hi-rank">' + (i + 1) + "</span>" +
          '<span class="hi-main"><span class="hi-title">' + esc(e.title) + "</span>" +
          '<span class="hi-meta"><span>' + esc(due.text) + "</span></span></span>" +
          '<span class="hi-due ' + due.cls + '">' + esc(due.count || "临近") + "</span>" +
          "</a></li>";
      });
      html += "</ol>";
    }
    el.innerHTML = html;
    bindHero();
  }

  function bindHero() {
    Array.prototype.forEach.call($("hero").querySelectorAll("[data-goto]"), function (b) {
      b.onclick = function () { goDate(b.getAttribute("data-goto")); };
    });
    Array.prototype.forEach.call($("hero").querySelectorAll("[data-reset-aud]"), function (b) {
      b.onclick = function () { state.aud = ""; renderAll(); };
    });
    Array.prototype.forEach.call($("hero").querySelectorAll("[data-step]"), function (b) {
      b.onclick = function () { stepDate(+b.getAttribute("data-step")); };
    });
    Array.prototype.forEach.call($("hero").querySelectorAll(".hero-item"), function (a) {
      a.onclick = function (e) {
        e.preventDefault();
        var d = a.getAttribute("data-date");
        if (d && d !== state.date) goDate(d, { n: a.getAttribute("data-n") });
        else openNotice(a.getAttribute("data-n"));
      };
    });
  }

  /* ---------------- 受众 / 分类 ---------------- */
  function audCounts() {
    if (currentDay) {
      var c = {};
      currentDay.notices.forEach(function (n) {
        (n.audiences || []).forEach(function (a) { c[a] = (c[a] || 0) + 1; });
      });
      return c;
    }
    var e = entryOf(state.date);
    return e ? e.audience_counts || {} : {};
  }
  function renderAudChips() {
    var wrap = $("aud-chips");
    var counts = audCounts();
    var total = currentDay ? currentDay.relevant_count : (entryOf(state.date) ? entryOf(state.date).relevant_count : 0);
    var html = '<button class="chip' + (!state.aud ? " active" : "") + '" data-aud="">全部' +
      (state.q ? "" : '<span class="cnt">' + total + "</span>") + "</button>";
    AUD_ORDER.forEach(function (a) {
      html += '<button class="chip aud-' + (AUD_COLOR[a] || "ug") + (state.aud === a ? " active" : "") +
        '" data-aud="' + esc(a) + '">' + esc(a) +
        (state.q ? "" : '<span class="cnt">' + (counts[a] || 0) + "</span>") + "</button>";
    });
    wrap.innerHTML = html;
    Array.prototype.forEach.call(wrap.querySelectorAll("[data-aud]"), function (b) {
      b.onclick = function () {
        state.aud = b.getAttribute("data-aud");
        state.cat = "";
        renderAll();
      };
    });
  }
  function renderCatChips() {
    var wrap = $("cat-chips");
    var row = $("cat-row");
    if (!currentDay || state.q) { row.hidden = true; wrap.innerHTML = ""; return; }
    var counts = {};
    currentDay.notices.forEach(function (n) {
      if (state.aud && (n.audiences || []).indexOf(state.aud) < 0) return;
      counts[n.category] = (counts[n.category] || 0) + 1;
    });
    var cats = Object.keys(counts).sort(function (a, b) { return counts[b] - counts[a]; });
    if (cats.length < 2) { row.hidden = true; wrap.innerHTML = ""; return; }
    row.hidden = false;
    wrap.innerHTML = cats.map(function (c) {
      return '<button class="chip cat' + (state.cat === c ? " active" : "") + '" data-cat="' + esc(c) + '">' +
        esc(c) + '<span class="cnt">' + counts[c] + "</span></button>";
    }).join("");
    Array.prototype.forEach.call(wrap.querySelectorAll("[data-cat]"), function (b) {
      b.onclick = function () {
        state.cat = state.cat === b.getAttribute("data-cat") ? "" : b.getAttribute("data-cat");
        renderAll();
      };
    });
  }

  /* ---------------- 日历 ---------------- */
  function monthBounds() {
    if (!DAYS.length) return [monthOf(todayISO()), monthOf(todayISO())];
    return [monthOf(DAYS[DAYS.length - 1].date), monthOf(DAYS[0].date)];
  }
  function renderCalendar() {
    var bounds = monthBounds();
    if (!calMonth) calMonth = monthOf(state.date);
    if (calMonth < bounds[0]) calMonth = bounds[0];
    if (calMonth > bounds[1]) calMonth = bounds[1];
    var y = +calMonth.slice(0, 4), m = +calMonth.slice(5, 7);
    var first = new Date(y, m - 1, 1);
    var start = (first.getDay() + 6) % 7;
    var dim = new Date(y, m, 0).getDate();
    var cells = Math.ceil((start + dim) / 7) * 7;

    $("cal-title").textContent = y + "年" + m + "月";
    var monthDays = DAYS.filter(function (d) { return monthOf(d.date) === calMonth; });
    var monthCount = monthDays.reduce(function (a, d) { return a + d.relevant_count; }, 0);
    $("cal-sub").textContent = "共 " + monthCount + " 条 · " + monthDays.length + " 天有记录";

    var html = "";
    for (var i = 0; i < cells; i++) {
      var dnum = i - start + 1;
      if (dnum < 1 || dnum > dim) { html += '<span class="cal-cell empty"></span>'; continue; }
      var iso = calMonth + "-" + pad(dnum);
      var day = byDate[iso];
      var cls = "cal-cell" + (day ? " has-data" : "") +
        (iso === state.date ? " selected" : "") + (iso === todayISO() ? " today" : "");
      html += '<button type="button" class="' + cls + '" data-date="' + iso + '"' +
        (day && day.relevant_count ? "" : " disabled") +
        ' aria-label="' + iso + (day ? "，" + day.relevant_count + " 条" : "，无记录") + '">' +
        '<span class="cal-day">' + dnum + "</span>" +
        (day ? '<span class="cal-count' + (day.relevant_count ? " has" : "") + '">' + day.relevant_count + "</span>" : "") +
        "</button>";
    }
    $("cal-grid").innerHTML = html;
    Array.prototype.forEach.call($("cal-grid").querySelectorAll(".cal-cell.has-data"), function (b) {
      b.onclick = function () { goDate(b.getAttribute("data-date")); };
    });
    $("cal-prev").disabled = calMonth <= bounds[0];
    $("cal-next").disabled = calMonth >= bounds[1];
  }
  function applyCal() {
    $("calendar").classList.toggle("collapsed", calCollapsed);
    $("cal-toggle").textContent = calCollapsed ? "展开" : "收起";
  }

  /* ---------------- 卡片 ---------------- */
  function noticeCard(n, i) {
    var due = dueOf(n.key_time);
    var summary = n.summary || "";
    var dueHtml = due
      ? '<span class="n-due ' + due.cls + '"><span class="lbl">' + esc(due.label) + "</span>" + esc(due.text) + "</span>"
      : "";
    var meta = [n.category || "校内通知", n.unit, shortPublished(n.published_at)].filter(Boolean);
    if (n.content_level) meta.push(n.content_level);
    if (n.attachments && n.attachments.length) meta.push("附件 " + n.attachments.length + " 个");
    return '<article class="notice" id="n-' + esc(n.id) + '" data-id="' + esc(n.id) + '">' +
      '<div class="n-head">' +
        '<span class="n-idx">' + (i + 1) + "</span>" +
        '<div class="n-head-main">' +
          '<h3 class="n-title">' + esc(n.title) + "</h3>" +
          '<div class="n-tags">' + audTags(n.audiences, 4) + dueHtml + "</div>" +
        "</div>" +
      "</div>" +
      '<div class="n-body">' +
        '<div class="n-meta">' + meta.map(function (x, j) {
          return j === 0 ? '<span class="cat-tag">' + esc(x) + "</span>" : "<span>" + esc(x) + "</span>";
        }).join("") + "</div>" +
        (summary ? '<p class="n-summary">' + esc(summary) + "</p>" : "") +
        deadlinesBlock(n) + actionsBlock(n) + attachmentsBlock(n) +
        (n.has_full_text ? fullTextBlock(n) : "") +
        '<div class="n-actions">' +
          '<a class="btn btn-primary" href="' + esc(n.url) + '" target="_blank" rel="noopener">OA 原文</a>' +
          '<button class="btn js-link" type="button">复制链接</button>' +
          '<button class="btn js-copy" type="button">复制这条</button>' +
        "</div>" +
      "</div></article>";
  }
  function fullTextBlock(n) {
    var text = fullTextMap[n.id] || "";
    if (!text) return "";
    return '<details class="src-fold">' +
      '<summary>查看通知原文 <span>' + text.length + ' 字</span></summary>' +
      '<pre class="full-text">' + esc(text) + "</pre>" +
      "</details>";
  }

  function deadlinesBlock(n) {
    if (!n.deadlines || !n.deadlines.length) return "";
    var html = '<div class="field"><div class="field-title time">重要时间节点</div><ul class="dl-list">';
    n.deadlines.forEach(function (d) {
      html += "<li><span class=\"lbl\">" + esc(d.label || "时间") + '</span><span class="val">' + esc(d.time) + "</span></li>";
    });
    return html + "</ul></div>";
  }
  function actionsBlock(n) {
    if (!n.actions || !n.actions.length) return "";
    return '<div class="field"><div class="field-title act">需要做什么</div><ol class="act-list">' +
      n.actions.map(function (a) { return "<li>" + esc(a) + "</li>"; }).join("") + "</ol></div>";
  }
  function attachmentsBlock(n) {
    if (!n.attachments || !n.attachments.length) return "";
    var html = '<div class="att-block"><div class="att-title">附件 ' + n.attachments.length + " 个</div><ul class=\"att-list\">";
    n.attachments.forEach(function (a, idx) {
      html += "<li>" +
        '<span class="att-idx">' + (idx + 1) + "</span>" +
        '<span class="att-kind">' + esc(a.kind || "文件") + "</span>" +
        '<a href="' + esc(a.url) + '" target="_blank" rel="noopener">' + esc(a.name) + "</a>" +
        (a.hint ? '<span class="att-hint">' + esc(a.hint) + "</span>" : "") +
        (a.direct === false ? '<span class="att-fallback">原文页下载</span>' : "") +
        "</li>";
    });
    return html + "</ul></div>";
  }

  /* ---------------- 当日列表 ---------------- */
  function filteredNotices() {
    if (!currentDay) return [];
    return currentDay.notices.filter(function (n) {
      if (state.cat && n.category !== state.cat) return false;
      if (state.aud && (n.audiences || []).indexOf(state.aud) < 0) return false;
      return true;
    });
  }
  function renderList() {
    var content = $("content");
    var head = document.querySelector(".section-head");
    $("search-state").hidden = true;

    if (state.q) { head.hidden = true; return; }
    head.hidden = false;

    if (state.loading && !currentDay) {
      $("list-title").textContent = "正在加载…";
      $("list-count").textContent = "";
      content.innerHTML = '<div class="loading-row"></div><div class="loading-row"></div><div class="loading-row"></div>';
      return;
    }
    if (!currentDay) {
      $("list-title").textContent = "暂无数据";
      $("list-count").textContent = "";
      content.innerHTML = emptyBlock("没有找到这一天的数据", "请选择日历中有数字的日期，或回到最近一期。",
        latestNonEmpty() ? { label: "看最近一期", date: latestNonEmpty().date } : null);
      bindEmpty();
      return;
    }

    var list = filteredNotices();
    var title = state.cat ? state.cat : (state.aud ? state.aud + "通知" : "全部通知");
    $("list-title").textContent = title;
    $("list-count").textContent = list.length === currentDay.notices.length
      ? "共 " + list.length + " 条"
      : "显示 " + list.length + " / " + currentDay.notices.length + " 条";

    var html = "";
    if (currentDay.relevant_count === 0) {
      html += emptyBlock("这一天没有新通知",
        currentDay.summary_note || "已完整扫描当日 OA，未发现新发布的通知。可在日历中切换其他日期。",
        latestNonEmpty() && latestNonEmpty().date !== currentDay.date
          ? { label: "看最近一期（" + cnDate(latestNonEmpty().date) + "）", date: latestNonEmpty().date }
          : null);
    } else if (!list.length) {
      html += emptyBlock("这个筛选下没有通知",
        "当天共 " + currentDay.notices.length + " 条，试试切换受众或分类。", null);
      html += '<div class="suggest-row" style="margin-top:-6px">' +
        '<button class="chip" type="button" data-clear="1">清除筛选</button></div>';
    } else {
      if (currentDay.summary_note && currentDay.relevant_count > 0) {
        html += noteBlock(currentDay.summary_note);
      }
      list.forEach(function (n, i) { html += noticeCard(n, i); });
    }
    html += scannedBlock(currentDay);
    content.innerHTML = html;
    bindEmpty();
    bindList();
  }

  function emptyBlock(title, sub, action) {
    return '<div class="empty"><div class="big">🗂</div><div class="ttl">' + esc(title) + "</div>" +
      "<p>" + esc(sub || "") + "</p>" +
      (action ? '<button class="btn btn-primary" type="button" data-goto="' + action.date + '">' + esc(action.label) + "</button>" : "") +
      "</div>";
  }
  function noteBlock(text) {
    if (!text) return "";
    if (text.length <= 90) return '<div class="note-card">' + esc(text) + "</div>";
    return '<details class="day-note"><summary>当日说明 · 收录口径与扫描情况</summary><p>' + esc(text) + "</p></details>";
  }
  function scannedBlock(day) {
    if (!day.scanned || !day.scanned.length) return "";
    var html = '<details class="disclose"><summary>查看当日全部 ' + day.scanned.length + " 条通知一览</summary>" +
      '<div class="disclose-body"><ul class="scan-list">';
    day.scanned.forEach(function (s) {
      html += '<li><span class="tag-mini tag-in">已收录</span><span class="t">' + esc(s.title) + "</span>" +
        '<span class="u">' + esc(s.unit) + " · " + esc(shortPublished(s.published_at)) + "</span></li>";
    });
    return html + "</ul></div></details>";
  }
  function bindEmpty() {
    Array.prototype.forEach.call(document.querySelectorAll("[data-goto]"), function (b) {
      if (b.closest("#hero")) return;
      b.onclick = function () { goDate(b.getAttribute("data-goto")); };
    });
    Array.prototype.forEach.call(document.querySelectorAll("[data-clear]"), function (b) {
      b.onclick = function () { state.aud = ""; state.cat = ""; renderAll(); };
    });
  }
  function bindList() {
    var content = $("content");
    content.onclick = function (e) {
      var t = e.target;
      var link = t.closest(".js-link");
      var copy = t.closest(".js-copy");
      if (link) {
        e.preventDefault();
        copyAndTell(linkFor(currentDay.date, link.closest(".notice").getAttribute("data-id")), "链接已复制");
      } else if (copy) {
        e.preventDefault();
        var art = copy.closest(".notice");
        var n = currentDay.notices.filter(function (x) { return x.id === art.getAttribute("data-id"); })[0];
        if (n) copyAndTell(noticeShareText(currentDay, n), "这条通知的摘要已复制");
      }
    };
  }

  /* ---------------- 搜索 ---------------- */
  function setSearchState(text, busy) {
    var el = $("search-state");
    if (!text) { el.hidden = true; return; }
    el.hidden = false;
    el.textContent = text;
    el.classList.toggle("busy", !!busy);
  }
  function ensureSearch() {
    if (SEARCH) return Promise.resolve(SEARCH);
    if (searchPromise) return searchPromise;
    setSearchState("加载索引…", true);
    searchPromise = new Promise(function (resolve, reject) {
      var s = document.createElement("script");
      s.src = "data/search_index.js" + assetVersion();
      s.async = true;
      s.onload = function () {
        SEARCH = window.__JLU_SEARCH__;
        if (!SEARCH || !SEARCH.docs) reject(new Error("索引为空"));
        else resolve(SEARCH);
      };
      s.onerror = function () { reject(new Error("索引加载失败")); };
      document.head.appendChild(s);
    }).then(function (s) {
      searchError = "";
      return s;
    }).catch(function (err) {
      searchPromise = null;
      searchError = err.message || "索引加载失败";
      throw err;
    });
    return searchPromise;
  }
  function tokenize(text) {
    var t = String(text || "").toLowerCase();
    var out = [], m;
    var reEn = /[a-z]{2,}[0-9]*|[0-9]{2,}/g;
    while ((m = reEn.exec(t))) out.push(m[0]);
    var reZh = /[\u4e00-\u9fa5]+/g;
    var STOP = "的了是在有和与及为对请于将按各等并或就都也很更最把被让给从向到过着呢吗啊吧么之其以而且但如所这那此该些个我你他她它们";
    while ((m = reZh.exec(t))) {
      var seg = m[0];
      for (var i = 0; i < seg.length - 1; i++) {
        var bg = seg.substr(i, 2);
        if (STOP.indexOf(bg[0]) >= 0 || STOP.indexOf(bg[1]) >= 0) continue;
        out.push(bg);
      }
    }
    return out;
  }
  function buildQuery(q) {
    var norm = q.toLowerCase().replace(/[，。！？、；：“”‘’（）()\[\]{}]/g, " ").replace(/\s+/g, " ").trim();
    var terms = {}, concepts = [];
    function add(text, w) { tokenize(text).forEach(function (t) { terms[t] = (terms[t] || 0) + w; }); }
    add(norm, 1);
    ["什么", "么时", "时候", "怎么", "如何", "哪天", "多少", "哪里", "哪些", "请问"].forEach(function (t) { delete terms[t]; });
    var GENERIC = { "截止": .35, "时间": .5, "报名": .7, "通知": .25, "关于": .2, "工作": .3, "进行": .3, "有关": .2 };
    Object.keys(terms).forEach(function (t) { if (GENERIC[t]) terms[t] *= GENERIC[t]; });
    (norm.match(/[\u4e00-\u9fa5]{2,}/g) || []).forEach(function (s) { if (concepts.indexOf(s) < 0) concepts.push(s); });
    (norm.match(/[a-z]{2,}[0-9]*/g) || []).forEach(function (s) { if (concepts.indexOf(s) < 0) concepts.push(s); });
    var core = [];
    tokenize(norm).forEach(function (t) { if (terms[t] !== undefined && core.indexOf(t) < 0) core.push(t); });
    var SYN = SEARCH.synonyms || {};
    Object.keys(SYN).forEach(function (key) {
      var group = SYN[key] || [];
      var hit = norm.indexOf(key) >= 0 || group.some(function (s) { return norm.indexOf(String(s).toLowerCase()) >= 0; });
      if (!hit) return;
      if (concepts.indexOf(key) < 0) concepts.push(key);
      add(key, .9);
      group.forEach(function (s) { add(s, .45); });
    });
    return { norm: norm, terms: terms, concepts: concepts, core: core };
  }
  function semanticSearch(q) {
    if (!SEARCH) return null;
    var Q = buildQuery(q);
    var docs = SEARCH.docs, N = SEARCH.N || docs.length, avgdl = SEARCH.avgdl || 1;
    var k1 = 1.2, b = .75;
    var scores = new Float64Array(docs.length), coreHits = new Int32Array(docs.length);
    var coreSet = {};
    (Q.core || []).forEach(function (t) { coreSet[t] = 1; });
    Object.keys(Q.terms).forEach(function (term) {
      var plist = SEARCH.postings[term];
      if (!plist) return;
      var df = SEARCH.df[term] || plist.length;
      var idf = Math.log(1 + (N - df + .5) / (df + .5));
      var w = Q.terms[term];
      for (var i = 0; i < plist.length; i++) {
        var di = plist[i][0], tf = plist[i][1];
        var dl = docs[di].len || 1;
        scores[di] += w * idf * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * dl / avgdl));
        if (coreSet[term]) coreHits[di] += 1;
      }
    });
    var need = Q.core.length <= 2 ? 1 : Math.ceil(Q.core.length * .4);
    var phrase = Q.norm.replace(/\s+/g, "");
    if (phrase.length >= 2) {
      docs.forEach(function (doc, di) {
        if (!scores[di]) return;
        if (String(doc.title).toLowerCase().indexOf(phrase) >= 0) scores[di] += 6;
        else if (String(doc.summary).toLowerCase().indexOf(phrase) >= 0) scores[di] += 3;
      });
    }
    var TOP = SEARCH.topics || {};
    Object.keys(TOP).forEach(function (topic) {
      if (!TOP[topic].some(function (k) { return Q.norm.indexOf(String(k).toLowerCase()) >= 0; })) return;
      docs.forEach(function (doc, di) { if ((doc.topics || []).indexOf(topic) >= 0) scores[di] += 2.5; });
    });
    var out = [];
    for (var di = 0; di < scores.length; di++) {
      if (scores[di] <= 0) continue;
      if (need && coreHits[di] < need) continue;
      var doc = docs[di];
      if (state.aud && (doc.audiences || []).indexOf(state.aud) < 0) continue;
      var hay = (doc.title + " " + doc.summary).toLowerCase();
      var terms = Q.concepts.filter(function (c) { return c.length >= 2 && hay.indexOf(String(c).toLowerCase()) >= 0; });
      out.push({ doc: doc, score: scores[di], terms: terms.slice(0, 5) });
    }
    out.sort(function (a, b) { return b.score - a.score; });
    if (out.length) {
      var top = out[0].score;
      out = out.filter(function (r) { return r.score >= top * .15; });
    }
    return { q: q, qmeta: Q, results: out.slice(0, 60), total: out.length };
  }
  function highlight(text, terms) {
    var s = esc(text);
    if (!terms || !terms.length) return s;
    var list = terms.filter(function (t) { return t && t.length >= 2; })
      .sort(function (a, b) { return b.length - a.length; })
      .map(function (t) { return String(t).replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); });
    if (!list.length) return s;
    try { return s.replace(new RegExp("(" + list.join("|") + ")", "gi"), "<mark>$1</mark>"); }
    catch (e) { return s; }
  }

  function renderSearch() {
    var content = $("content");
    var head = document.querySelector(".section-head");
    head.hidden = true;
    $("list-title").textContent = "搜索";

    if (!SEARCH) {
      content.innerHTML = '<div class="search-loading"><div>正在加载本地搜索索引…</div>' +
        '<div style="font-size:11.5px;margin-top:4px;color:#98a3b5">约 3MB，仅首次搜索时加载</div>' +
        '<div class="bar"><i></i></div></div>';
      ensureSearch().then(function () {
        if (state.q) renderSearch();
      }).catch(function (err) {
        content.innerHTML = emptyBlock("搜索索引加载失败", err.message + "。请检查网络或刷新页面重试。", null) +
          '<div class="suggest-row"><button class="chip" type="button" data-retry="1">重试</button></div>';
        var b = content.querySelector("[data-retry]");
        if (b) b.onclick = function () { searchError = ""; searchPromise = null; renderSearch(); };
      });
      return;
    }

    var res = semanticSearch(state.q);
    if (!res) res = { q: state.q, qmeta: { concepts: [] }, results: [], total: 0 };
    setSearchState("命中 " + res.total + " 条", false);

    var html = '<div class="search-head"><div class="search-title"><b>搜索</b>' +
      '<span class="q">「' + esc(state.q) + "」</span><span class=\"cnt\">命中 " + res.total + " 条</span></div>" +
      '<div class="search-note">本地检索 · 同义词扩展 · 相关度排序</div></div>';

    if (!res.results.length) {
      content.innerHTML = html + emptyBlock("没有找到相关通知",
        "换个更宽泛的说法试试，比如「奖学金」「四六级」「转专业」「宿舍」「讲座」。", null) +
        '<div class="suggest-row">' + ["奖学金", "四六级", "转专业", "宿舍", "讲座", "就业"].map(function (s) {
          return '<button class="chip" type="button" data-q="' + s + '">' + s + "</button>";
        }).join("") + "</div>";
      bindSuggest();
      return;
    }
    var max = res.results[0].score, min = res.results[res.results.length - 1].score;
    res.results.forEach(function (r) {
      var d = r.doc;
      var pct = max > min ? Math.round(60 + 39 * (r.score - min) / (max - min)) : 92;
      var due = d.key_time ? dueOf(d.key_time) : null;
      html += '<a class="s-row" href="#date=' + encodeURIComponent(d.date) + "&n=" + encodeURIComponent(d.id) +
        '" data-date="' + d.date + '" data-n="' + d.id + '">' +
        '<div class="s-top"><span class="s-date">' + esc(cnDate(d.date)) + "</span>" + audTags(d.audiences, 2) + "</div>" +
        '<div class="s-title">' + highlight(d.title, r.terms) + "</div>" +
        '<div class="s-sum">' + highlight(d.summary, r.terms) + "</div>" +
        '<div class="s-foot">' + (d.unit ? "<span>" + esc(d.unit) + "</span>" : "") +
        (due ? '<span>· ' + esc(due.label) + " " + esc(due.text) + "</span>" : "") +
        '<span class="s-score">相关度 ' + pct + '</span><span class="s-arrow">查看 ›</span></div></a>';
    });
    if (res.total > res.results.length) {
      html += '<div class="note-card">共命中 ' + res.total + " 条，按相关度显示前 " + res.results.length + " 条。补充关键词可缩小范围。</div>";
    }
    content.innerHTML = html;
    Array.prototype.forEach.call(content.querySelectorAll(".s-row"), function (a) {
      a.onclick = function (e) {
        e.preventDefault();
        goDate(a.getAttribute("data-date"), { n: a.getAttribute("data-n") });
      };
    });
    bindSuggest();
  }
  function bindSuggest() {
    Array.prototype.forEach.call(document.querySelectorAll("[data-q]"), function (b) {
      b.onclick = function () {
        var q = b.getAttribute("data-q");
        $("search").value = q;
        state.q = q;
        state.cat = "";
        state.n = "";
        syncHash();
        renderAll();
      };
    });
  }

  /* ---------------- 分享 ---------------- */
  function noticeShareText(day, n) {
    var due = n.key_time ? dueOf(n.key_time) : null;
    var lines = ["【吉大通知】" + n.title];
    lines.push(n.unit + " · " + shortPublished(n.published_at));
    if (n.summary) lines.push(n.summary.length > 120 ? n.summary.slice(0, 120) + "…" : n.summary);
    if (due) lines.push("关键时间：" + due.label + " " + due.text);
    lines.push("详情与附件：" + linkFor(day.date, n.id));
    return lines.join("\n");
  }
  function searchShareText() {
    return ["在「吉大通知速览」里搜「" + state.q + "」",
      "结果页：" + pageBase() + "#q=" + encodeURIComponent(state.q),
      "本地检索，不联网、不需要登录"].join("\n");
  }
  function openShare(type, notice) {
    shareCtx = { type: type, notice: notice || null, day: currentDay };
    var url;
    if (type === "notice" && notice && currentDay) url = linkFor(currentDay.date, notice.id);
    else if (type === "search") url = pageBase() + "#q=" + encodeURIComponent(state.q);
    else url = linkFor(state.date);
    $("share-title").textContent = type === "notice" ? "分享这条通知"
      : (type === "search" ? "分享这次搜索" : "分享 " + cnDate(state.date) + " 的通知");
    $("share-sub").textContent = "复制下面这条链接，发给同学即可打开对应内容。";
    $("share-preview").textContent = url;
    $("share-modal").hidden = false;
    document.body.style.overflow = "hidden";
  }
  function closeShare() {
    $("share-modal").hidden = true;
    document.body.style.overflow = "";
  }
  /* ---------------- 数据加载 ---------------- */
  function loadDay(date) {
    if (dayCache[date]) return Promise.resolve(dayCache[date]);
    var existing = (window.__JLU_DAYS__ || {})[date];
    if (existing) { dayCache[date] = existing; return Promise.resolve(existing); }
    return new Promise(function (resolve, reject) {
      var s = document.createElement("script");
      s.src = "data/days/" + date + ".js" + assetVersion();
      s.async = true;
      s.onload = function () {
        var d = (window.__JLU_DAYS__ || {})[date];
        if (!d) { reject(new Error("这一天的数据为空")); return; }
        dayCache[date] = d;
        resolve(d);
      };
      s.onerror = function () { reject(new Error("无法加载 " + date + " 的数据")); };
      document.head.appendChild(s);
    });
  }

  function goDate(date, opts) {
    if (!byDate[date]) return;
    opts = opts || {};
    var seq = ++loadSeq;
    state.date = date;
    state.cat = "";
    state.n = opts.n || "";
    state.loading = true;
    state.q = "";
    var s = $("search");
    if (s) s.value = "";
    currentDay = null;
    calMonth = monthOf(date);
    syncHash();
    renderAll();
    loadDay(date).then(function (day) {
      if (seq !== loadSeq || state.date !== date) return;
      state.loading = false;
      currentDay = day;
      fullTextMap = {};
      day.notices.forEach(function (n) { if (n.has_full_text) fullTextMap[n.id] = n.full_text; });
      renderAll();
      if (state.n) focusNotice(state.n);
    }).catch(function (err) {
      if (seq !== loadSeq) return;
      state.loading = false;
      currentDay = null;
      renderAll();
      $("content").innerHTML = emptyBlock("加载失败", err.message + "。请刷新页面重试。", null);
    });
  }
  function openNotice(id) {
    if (!currentDay) return;
    var n = currentDay.notices.filter(function (x) { return x.id === id; })[0];
    if (!n) return;
    state.n = id;
    syncHash();
    focusNotice(id);
  }
  function stepDate(delta) {
    var idx = -1;
    for (var i = 0; i < DAYS.length; i++) if (DAYS[i].date === state.date) { idx = i; break; }
    if (idx < 0) return;
    for (var j = idx + delta; j >= 0 && j < DAYS.length; j += delta) {
      if (DAYS[j].relevant_count > 0) { goDate(DAYS[j].date); return; }
    }
    toast(delta > 0 ? "已经是最早一期了" : "已经是最新一期了");
  }
  function focusNotice(id) {
    var el = document.getElementById("n-" + id);
    if (!el) return;
    setTimeout(function () {
      var y = el.getBoundingClientRect().top + (window.pageYOffset || 0) - 66;
      window.scrollTo(0, Math.max(0, y));
      el.classList.add("flash");
      setTimeout(function () { el.classList.remove("flash"); }, 1800);
    }, 120);
  }

  /* ---------------- hash ---------------- */
  function parseHash() {
    var h = (location.hash || "").replace(/^#/, "");
    var out = { date: "", n: "", q: "" };
    h.split("&").forEach(function (kv) {
      var i = kv.indexOf("=");
      if (i < 0) return;
      var k = kv.slice(0, i), v = decodeURIComponent(kv.slice(i + 1).replace(/\+/g, " "));
      if (k === "date") out.date = v;
      else if (k === "n") out.n = v;
      else if (k === "q") out.q = v;
    });
    return out;
  }
  function syncHash() {
    var parts = [];
    if (state.q) parts.push("q=" + encodeURIComponent(state.q));
    else {
      parts.push("date=" + state.date);
      if (state.n) parts.push("n=" + encodeURIComponent(state.n));
    }
    try { history.replaceState(null, "", "#" + parts.join("&")); } catch (e) { /* file:// 可能不支持 */ }
  }
  function applyHash() {
    var h = parseHash();
    if (h.q) {
      state.q = h.q;
      $("search").value = h.q;
      state.loading = false;
      renderAll();
      return;
    }
    if (state.q) { state.q = ""; $("search").value = ""; }
    if (h.date && byDate[h.date]) {
      if (h.date !== state.date || !currentDay) goDate(h.date, { n: h.n });
      else if (h.n && h.n !== state.n) { state.n = h.n; focusNotice(h.n); }
    } else if (!currentDay) {
      goDate(state.date);
    }
  }

  /* ---------------- 总渲染 ---------------- */
  function renderAll() {
    renderHero();
    renderAudChips();
    renderCatChips();
    renderCalendar();
    var searching = !!state.q;
    $("hero").hidden = searching;
    $("calendar").hidden = searching;
    $("hot-row").hidden = searching;
    if (!searching) renderList();
    else renderSearch();
    applyCal();
  }

  /* ---------------- 启动 ---------------- */
  function boot() {
    if (!DAYS.length) {
      $("hero").innerHTML = '<div class="hero-empty"><div class="big">数据还没生成</div><p>请先运行 scripts/build_site.py。</p></div>';
      return;
    }
    var h = parseHash();
    var latest = latestNonEmpty();
    state.date = (h.date && byDate[h.date]) ? h.date
      : (byDate[todayISO()] && byDate[todayISO()].relevant_count > 0 ? todayISO()
        : (latest ? latest.date : DAYS[0].date));
    state.q = h.q || "";
    state.n = h.n || "";
    if (state.q) $("search").value = state.q;

    try {
      var pref = localStorage.getItem("jlu.cal");
      calCollapsed = pref === null ? true : pref === "1";
    } catch (e) { calCollapsed = window.innerWidth < 700; }
    calMonth = monthOf(state.date);

    $("footer-gen").textContent = "数据生成时间：" + String(INDEX.generated_at || "").replace("T", " ");
    if (INDEX.source_url) {
      $("src-link").href = INDEX.source_url;
      if ($("disclaimer-src")) $("disclaimer-src").href = INDEX.source_url;
    }

    // 首次渲染：hero / 日历 / 筛选立即可见，列表按天异步加载
    if (state.q) renderAll();
    else {
      state.loading = true;
      renderAll();
      goDate(state.date, { n: state.n });
    }

    var timer = null;
    $("search").oninput = function () {
      var v = this.value.trim();
      clearTimeout(timer);
      timer = setTimeout(function () {
        state.q = v;
        state.cat = "";
        state.n = "";
        if (!v && !currentDay) { goDate(state.date); return; }
        if (!v) { state.loading = false; }
        syncHash();
        renderAll();
        if (!v) window.scrollTo(0, 0);
      }, 180);
    };
    $("search").onkeydown = function (e) {
      if (e.key === "Escape") { this.value = ""; state.q = ""; syncHash(); renderAll(); }
    };

    $("cal-prev").onclick = function () { calMonth = shiftMonth(calMonth, -1); renderCalendar(); };
    $("cal-next").onclick = function () { calMonth = shiftMonth(calMonth, 1); renderCalendar(); };
    $("cal-latest").onclick = function () {
      if (latest) goDate(latest.date);
    };
    $("cal-toggle").onclick = function () {
      calCollapsed = !calCollapsed;
      try { localStorage.setItem("jlu.cal", calCollapsed ? "1" : "0"); } catch (e) { /* ignore */ }
      applyCal();
    };

    $("share-btn").onclick = function () {
      if (state.q) { openShare("search"); return; }
      if (currentDay) openShare("day");
      else toast("等这一天的通知加载完再分享");
    };
    $("share-link").onclick = function () {
      var ctx = shareCtx || {};
      var url;
      if (ctx.type === "notice" && ctx.notice && ctx.day) url = linkFor(ctx.day.date, ctx.notice.id);
      else if (ctx.type === "search") url = pageBase() + "#q=" + encodeURIComponent(state.q);
      else url = ctx.day ? linkFor(ctx.day.date) : pageBase();
      copyAndTell(url, "链接已复制");
    };
    Array.prototype.forEach.call(document.querySelectorAll("[data-close]"), function (el) {
      el.onclick = closeShare;
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && !$("share-modal").hidden) closeShare();
    });


    window.addEventListener("hashchange", function () {
      if (SUPPRESS_HASH) return;
      applyHash();
    });
    window.addEventListener("popstate", function () { applyHash(); });

    bindSuggest();
    if (state.q) renderAll();
  }

  boot();
})();






