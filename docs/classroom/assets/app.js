/* 吉大空教室看板 · 前端逻辑（多校区版）
   数据来源：data/board-data.js（由 scripts/fetch_kxjs.py 生成）
   结构：
     snapshots[date].meta.campuses  = [{code,name,short}]
     snapshots[date].meta.buildings = [{code,name,campus,campus_code,short,default,rooms}]
     snapshots[date].rooms          = [[楼栋代码, 教室名, 类型, 座位数, "12位0/1串"]]
   1 = 该节空闲。 */
(function () {
  'use strict';

  var DATA = window.BOARD_DATA;
  var boot = document.getElementById('boot');

  if (!DATA || !DATA.snapshots || !Object.keys(DATA.snapshots).length) {
    boot.innerHTML =
      '<div class="empty"><b>还没有数据</b>' +
      '先运行 <code>python scripts/fetch_kxjs.py --date today --days 5</code> 抓取真实数据。</div>';
    boot.classList.remove('gone');
    return;
  }

  var $ = function (id) { return document.getElementById(id); };
  var dates = Object.keys(DATA.snapshots).sort().reverse();
  var todayStr = ymd(new Date());

  var state = {
    date: null,
    campus: null,
    sel: {},          // 楼栋代码 -> true
    s: 1,
    e: 12,
    onlyFree: false,
    minSeats: 0,
    q: '',
    focus: null,      // 楼栋代码
    folded: {}
  };

  /* ------------------------------------------------------------ 小工具 */
  function ymd(d) {
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') +
      '-' + String(d.getDate()).padStart(2, '0');
  }
  function snap() { return DATA.snapshots[state.date]; }
  function periods() { return snap().meta.periods; }
  function allBuildings() { return snap().meta.buildings || []; }
  function campuses() { return snap().meta.campuses || []; }
  function campusOf(code) {
    var list = campuses();
    for (var i = 0; i < list.length; i++) if (list[i].code === code) return list[i];
    return null;
  }
  function campusBuildings(code) {
    return allBuildings().filter(function (b) { return b.campus_code === code; });
  }
  function buildingOf(code) {
    var list = allBuildings();
    for (var i = 0; i < list.length; i++) if (list[i].code === code) return list[i];
    return null;
  }
  function selectedBuildings() {
    return campusBuildings(state.campus).filter(function (b) { return state.sel[b.code]; });
  }
  function pct(a, b) { return b ? Math.round(a / b * 100) : 0; }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }
  function natKey(s) {
    return String(s).split(/(\d+)/).map(function (t) {
      return /^\d+$/.test(t) ? parseInt(t, 10) : t;
    });
  }
  function cmpName(a, b) {
    var ka = natKey(a), kb = natKey(b);
    for (var i = 0; i < Math.min(ka.length, kb.length); i++) {
      if (ka[i] === kb[i]) continue;
      if (typeof ka[i] === 'number' && typeof kb[i] === 'number') return ka[i] - kb[i];
      return String(ka[i]).localeCompare(String(kb[i]), 'zh');
    }
    return ka.length - kb.length;
  }

  /* 房间表：每个日期只做一次「楼栋代码 -> 房间数组」的索引 */
  function roomsByBuilding() {
    var s = snap();
    if (s._idx) return s._idx;
    var map = {};
    (s.rooms || []).forEach(function (a) {
      var o = { bc: a[0], name: a[1], kind: a[2], seats: a[3], free: a[4] };
      (map[a[0]] || (map[a[0]] = [])).push(o);
    });
    s._idx = map;
    return map;
  }
  function roomsOf(bcode) { return roomsByBuilding()[bcode] || []; }
  function roomKey(room) { return room.bc + '|' + room.name; }

  function rangeList() {
    var out = [];
    for (var p = state.s; p <= state.e; p++) out.push(p);
    return out;
  }
  function isFullDay() { return state.s === 1 && state.e === 12; }
  function rangeWord(full) { return full ? '整天空闲' : '该时段全空'; }
  function rangeTag() {
    return isFullDay() ? '整天空闲'
      : (state.s === state.e ? '第 ' + state.s + ' 节全空' : '第 ' + state.s + '–' + state.e + ' 节全空');
  }
  function isFree(room, p) { return room.free.charAt(p - 1) === '1'; }
  function freeInRange(room) {
    for (var p = state.s; p <= state.e; p++) if (!isFree(room, p)) return false;
    return true;
  }
  function freeCount(room) {
    var n = 0;
    for (var p = 1; p <= 12; p++) if (isFree(room, p)) n++;
    return n;
  }
  function runLen(room, p) {
    if (!isFree(room, p)) return 0;
    var a = p, b = p;
    while (a - 1 >= 1 && isFree(room, a - 1)) a--;
    while (b + 1 <= 12 && isFree(room, b + 1)) b++;
    return b - a + 1;
  }
  function shortName(room, b) {
    var n = String(room.name || '');
    // 真实数据形如「前卫-逸夫楼-101虚拟演播」「南岭-(一)-101」「133实验室」
    n = n.replace(/^(前卫|南岭|新民|朝阳|南湖|和平)\s*-+\s*/, '');
    var bname = typeof b === 'string' ? b : ((b && b.name) || '');
    var alias = bname.replace(/教学楼$/, '').replace(/楼$/, '');
    var prefixes = [bname, alias + '教学楼', alias + '实验楼', alias, '教学楼', '实验楼', '校区'];
    if (b && b.alias) prefixes = b.alias.concat(prefixes);

    for (var k = 0; k < 6; k++) {
      var hit = false;
      for (var i = 0; i < prefixes.length; i++) {
        var p = prefixes[i];
        if (p && p.length && n.indexOf(p) === 0) {
          n = n.slice(p.length);
          hit = true;
        }
      }
      var m = n.match(/^[-－—_\s]+/);
      if (m) { n = n.slice(m[0].length); hit = true; }
      if (!hit) break;
    }

    n = n.replace(/[（(].*$/, '');
    return (n || room.name).trim();
  }
  function floorOf(room, b) {
    var m = /(\d{3,4})/.exec(shortName(room, b));
    if (!m) return '其他';
    return m[1].charAt(0);
  }
  function nowPeriod() {
    if (state.date !== todayStr) return 0;
    var d = new Date();
    var cur = d.getHours() * 60 + d.getMinutes();
    var P = periods();
    for (var i = 0; i < P.length; i++) {
      var a = hm2min(P[i].from), b = hm2min(P[i].to);
      if (cur >= a && cur <= b) return P[i].n;
      if (cur < a) return P[i].n;
    }
    return 12;
  }
  function isLive() {
    if (state.date !== todayStr) return false;
    var np = nowPeriod();
    if (!np) return false;
    var P = periods()[np - 1];
    var d = new Date();
    var cur = d.getHours() * 60 + d.getMinutes();
    return cur >= hm2min(P.from) && cur <= hm2min(P.to);
  }
  function hm2min(t) {
    var x = t.split(':');
    return parseInt(x[0], 10) * 60 + parseInt(x[1], 10);
  }

  /* ------------------------------------------------------------ 选择：校区 / 教学楼 */
  function defaultSelection(campusCode) {
    var bs = campusBuildings(campusCode);
    var picked = bs.filter(function (b) { return b.default; });
    if (!picked.length) picked = bs.slice(0, 3);
    var sel = {};
    picked.forEach(function (b) { sel[b.code] = true; });
    return sel;
  }

  function renderCampusBar() {
    var el = $('campusBar');
    el.innerHTML = campuses().map(function (c) {
      var n = campusBuildings(c.code).length;
      var rooms = campusBuildings(c.code).reduce(function (a, b) { return a + (b.rooms || 0); }, 0);
      return '<button type="button" class="campus-tab' +
        (c.code === state.campus ? ' is-on' : '') + '" data-c="' + esc(c.code) + '">' +
        '<b>' + esc(c.short || c.name) + '</b>' +
        '<small>' + n + ' 栋 · ' + rooms + ' 间</small></button>';
    }).join('');
  }

  function renderPick() {
    var bs = campusBuildings(state.campus);
    var n = selectedBuildings().length;
    $('pickCount').textContent = '已选 ' + n + ' / ' + bs.length + ' 栋';
    $('pickChips').innerHTML = bs.map(function (b) {
      var on = !!state.sel[b.code];
      return '<label class="pick-chip' + (on ? ' is-on' : '') + '">' +
        '<input type="checkbox" data-b="' + esc(b.code) + '"' + (on ? ' checked' : '') + '>' +
        '<span>' + esc(b.name) + '</span><em>' + (b.rooms || 0) + '</em></label>';
    }).join('');
  }

  /* ------------------------------------------------------------ 顶栏 */
  function renderDates() {
    var sel = $('dateSel');
    sel.innerHTML = dates.map(function (d) {
      var m = DATA.snapshots[d].meta;
      var label = d.slice(5) + ' 周' + (m.weekday_cn || '') +
        (d === todayStr ? '（今天）' : '');
      return '<option value="' + d + '">' + label + '</option>';
    }).join('');
    sel.value = state.date;
  }

  function renderStamp() {
    var m = snap().meta;
    var f = new Date(m.fetched_at);
    var hh = isNaN(f) ? '' : String(f.getHours()).padStart(2, '0') + ':' +
      String(f.getMinutes()).padStart(2, '0');
    var np = nowPeriod();
    var P = periods();
    var nowTxt = np
      ? (isLive() ? '当前' : '下一节') + ' <b>第 ' + np + ' 节</b>（' +
        P[np - 1].from + '–' + P[np - 1].to + '）'
      : '查看 ' + state.date.slice(5) + ' 的数据';
    $('stamp').innerHTML = nowTxt + '<br>抓取于 ' + (hh || '—') +
      ' · ' + esc(m.term || '') + ' · ' +
      (m.campuses ? m.campuses.length + ' 校区' : esc(m.campus || ''));
  }

  function renderBanner() {
    var el = $('banner');
    var m = snap().meta;
    if (m.demo) {
      el.hidden = false;
      el.className = 'banner';
      el.innerHTML = '<strong>示例数据</strong> 用于演示排版与交互，不是真实排课。';
      return;
    }
    var fetched = new Date(m.fetched_at);
    var ageDays = isNaN(fetched) ? 0 : Math.floor((Date.now() - fetched.getTime()) / 86400000);
    if (ageDays >= 2) {
      var level = ageDays >= 14 ? 'stale-hard' : 'stale-soft';
      el.hidden = false;
      el.className = 'banner ' + level;
      el.innerHTML = '<strong>数据快照 · ' + ageDays + ' 天前抓取</strong> ' +
        '本页是 ' + esc(state.date) + ' 的静态排课快照，不是实时数据；' +
        '课程调整、临时占用请以教室门口与教务系统为准。';
    } else {
      el.hidden = true;
      el.className = 'banner';
    }
  }

  /* ------------------------------------------------------------ 分享 */
  function toast(msg) {
    var t = $('toast');
    t.textContent = msg;
    t.hidden = false;
    t.classList.add('show');
    clearTimeout(toast._timer);
    toast._timer = setTimeout(function () {
      t.classList.remove('show');
      setTimeout(function () { t.hidden = true; }, 250);
    }, 2600);
  }

  function shareView() {
    var url;
    try {
      url = location.href.split('#')[0];
      if (!/^https?:/.test(url)) { toast('当前是本地预览地址，别人打不开；请先部署到线上再分享'); return; }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(url).then(function () { toast('链接已复制，发给同学即可打开同一视图'); },
          function () { fallbackCopy(url); });
      } else { fallbackCopy(url); }
    } catch (e) { toast('复制失败，请手动复制地址栏链接'); }
  }
  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); toast('链接已复制，发给同学即可打开同一视图'); }
    catch (e) { toast('复制失败，请手动复制地址栏链接'); }
    document.body.removeChild(ta);
  }

  /* ------------------------------------------------------------ 概览卡片 */
  function renderStrip() {
    var el = $('strip');
    var list = selectedBuildings();
    if (!list.length) {
      el.innerHTML = '<div class="pick-empty">还没有勾选教学楼 — 上面点一下楼名即可。</div>';
      return;
    }
    var np = nowPeriod();
    el.innerHTML = list.map(function (b) {
      var rooms = roomsOf(b.code);
      var avail = rooms.filter(freeInRange).length;
      var nowN = np ? rooms.filter(function (r) { return isFree(r, np); }).length : -1;
      var p = pct(avail, rooms.length);
      var sub = rangeTag() + ' · 共 ' + rooms.length + ' 间' +
        (nowN >= 0 ? ' · 此刻 ' + nowN + ' 间' : '');
      return '<div class="card' + (state.focus === b.code ? ' is-active' : '') +
        '" data-b="' + esc(b.code) + '" title="点击只看这栋 / 再点恢复">' +
        '<div class="card-top"><span class="card-name">' + esc(b.name) + '</span>' +
        '<span class="card-num">' + avail + '<small>间</small></span></div>' +
        '<div class="card-sub">' + sub + '</div>' +
        '<div class="meter"><i style="width:' + p + '%"></i></div>' +
        '</div>';
    }).join('');
  }

  /* ------------------------------------------------------------ 看板 */
  function renderBoard() {
    var el = $('board');
    el.classList.toggle('focus', !!state.focus);
    var list = selectedBuildings();
    if (!list.length) {
      el.innerHTML = '<div class="pick-empty"><b>请先勾选教学楼</b>' +
        '在上面的「教学楼」里点选要看哪几栋楼。</div>';
      return;
    }
    el.innerHTML = list.map(function (b) {
      if (state.focus && state.focus !== b.code) return '';
      return column(b, roomsOf(b.code));
    }).join('') || '<div class="empty">没有匹配的教室</div>';
  }

  function column(b, rooms) {
    var total = rooms.length;
    var avail = rooms.filter(freeInRange).length;
    var np = nowPeriod();
    var live = np ? rooms.filter(function (r) { return isFree(r, np); }).length : -1;

    var list = rooms.filter(function (r) {
      if (state.minSeats && (r.seats || 0) < state.minSeats) return false;
      if (state.q && shortName(r, b).toLowerCase().indexOf(state.q.toLowerCase()) < 0 &&
          r.name.toLowerCase().indexOf(state.q.toLowerCase()) < 0) return false;
      if (state.onlyFree && !freeInRange(r)) return false;
      return true;
    });

    var groups = {}, order = [];
    list.forEach(function (r) {
      var f = floorOf(r, b);
      if (!groups[f]) { groups[f] = []; order.push(f); }
      groups[f].push(r);
    });
    order.sort(function (a, b2) {
      if (a === '其他') return 1;
      if (b2 === '其他') return -1;
      return a.localeCompare(b2, 'zh', { numeric: true });
    });

    var rowsHtml = order.map(function (f) {
      var arr = groups[f].slice();
      arr.sort(function (x, y) {
        if (!isFullDay()) {
          var fx = freeInRange(x) ? 0 : 1, fy = freeInRange(y) ? 0 : 1;
          if (fx !== fy) return fx - fy;
        }
        return cmpName(x.name, y.name);
      });
      var hit = arr.filter(freeInRange).length;
      var key = b.code + '|' + f;
      var folded = !!state.folded[key];
      var head = '<button type="button" class="floor' + (folded ? ' folded' : '') +
        '" data-f="' + esc(key) + '" title="点击折叠/展开本层">' +
        '<span class="chev">' + (folded ? '▸' : '▾') + '</span>' +
        '<span>' + (f === '其他' ? '其他' : f + ' 层') + '</span>' +
        '<em>' + arr.length + ' 间 · ' + (isFullDay() ? '全空 ' : '可用 ') + hit +
        (folded ? ' · 已折叠' : '') + '</em></button>';
      return head + (folded ? '' : arr.map(function (r) { return rowHtml(r, b); }).join(''));
    }).join('');

    var body = rowsHtml || '<div class="empty"><b>这个时段没有可用教室</b>' +
      '换个节次，或取消「只看整段可用」。</div>';

    return '<section class="col" data-b="' + esc(b.code) + '">' +
      '<div class="col-head">' +
      '<div class="col-title"><span class="cname">' + esc(b.name) + '</span>' +
      '<span class="ccount">' + total + ' 间' +
      (live >= 0 ? ' · 此刻 ' + live : '') + '</span></div>' +
      '<div class="col-kpi"><b>' + avail + '</b> 间' + rangeWord(isFullDay()) +
      '<span class="pct">' + pct(avail, total) + '%</span></div>' +
      '</div>' +
      axisHtml() +
      '<div class="rows">' + body + '</div>' +
      '</section>';
  }

  function axisHtml() {
    var P = periods();
    var np = nowPeriod();
    var bands = '<div class="band-row"><span>上午</span><span>下午</span><span>晚上</span></div>';
    var quads = [1, 5, 9].map(function (start) {
      var cells = '';
      for (var p = start; p < start + 4; p++) {
        var cls = 'ax';
        if (p >= state.s && p <= state.e) cls += ' in-range';
        if (p === np) cls += ' cur';
        cells += '<button type="button" class="' + cls + '" data-p="' + p + '" title="第 ' +
          p + ' 节 ' + P[p - 1].from + '–' + P[p - 1].to + '">' + p + '</button>';
      }
      return '<div class="quad-head">' + cells + '</div>';
    }).join('');
    return '<div class="axis"><div class="axis-label">节次</div>' +
      '<div class="axis-cells">' + bands + quads + '</div></div>';
  }

  function rowHtml(r, b) {
    var cells = '';
    for (var g = 0; g < 3; g++) {
      var q = '<div class="quad">';
      for (var p = g * 4 + 1; p <= g * 4 + 4; p++) {
        var free = isFree(r, p);
        var cls = 'c' + (free ? ' f' : '');
        if (free && runLen(r, p) >= 4) cls += ' long';
        if (p < state.s || p > state.e) cls += ' dim';
        q += '<i class="' + cls + '" data-p="' + p + '"></i>';
      }
      q += '</div>';
      cells += q;
    }
    var availInRange = freeInRange(r);
    return '<div class="row' + (availInRange ? ' avail' : '') +
      '" data-key="' + esc(roomKey(r)) + '">' +
      '<button type="button" class="rname" title="' + esc(r.name) + '（' +
      (r.seats || '?') + ' 座）">' + esc(shortName(r, b)) +
      (r.seats ? '<em>' + r.seats + '</em>' : '') + '</button>' +
      '<div class="cells">' + cells + '</div>' +
      '</div>';
  }

  /* ------------------------------------------------------------ 抽屉 */
  function findRoom(key) {
    var bc = String(key).split('|')[0];
    var name = String(key).slice(bc.length + 1);
    var arr = roomsOf(bc);
    for (var i = 0; i < arr.length; i++) if (arr[i].name === name) return arr[i];
    return null;
  }

  function openRoom(key) {
    var r = findRoom(key);
    if (!r) return;
    var b = buildingOf(r.bc) || { name: '', campus: '' };
    var P = periods();
    var np = nowPeriod();
    var avail = freeInRange(r);
    var allDay = freeCount(r);

    var tl = P.map(function (pp) {
      var f = isFree(r, pp.n);
      var long = f && runLen(r, pp.n) >= 4;
      var inRange = pp.n >= state.s && pp.n <= state.e;
      return '<div class="tl" style="' + (inRange ? '' : 'opacity:.45') + '">' +
        '<span class="k">' + pp.n + ' 节</span>' +
        '<span class="v' + (f ? ' f' : '') + (long ? ' long' : '') + '"></span>' +
        '<span class="t">' + pp.from + '</span>' +
        '<span class="s' + (f ? ' f' : '') + '">' + (f ? '空闲' : '占用') + '</span>' +
        '</div>';
    }).join('');

    var gaps = [], start = 0;
    for (var p = 1; p <= 13; p++) {
      var free = p <= 12 && isFree(r, p);
      if (free && !start) start = p;
      if (!free && start) {
        gaps.push([start, p - 1]);
        start = 0;
      }
    }
    var gapHtml = gaps.length
      ? gaps.map(function (g) {
        var label = g[0] === g[1] ? '第 ' + g[0] + ' 节' : '第 ' + g[0] + '–' + g[1] + ' 节';
        return '<span class="gap">' + label + '<small>· ' + P[g[0] - 1].from + '–' +
          P[g[1] - 1].to + '</small></span>';
      }).join('')
      : '<span class="nogap">今天没有空闲时段</span>';

    $('drawerBody').innerHTML =
      '<div class="d-title">' + esc(r.name) + '</div>' +
      '<div class="d-sub">' + esc(b.campus || '') + ' · ' + esc(b.name || '') +
      (r.kind ? ' · ' + esc(r.kind) : '') +
      (r.seats ? ' · ' + r.seats + ' 座' : '') + '</div>' +
      '<div class="d-chips">' +
      '<span class="d-chip ' + (avail ? 'ok' : 'no') + '">' +
      (avail ? '所选时段可用' : '所选时段不可用') + '</span>' +
      '<span class="d-chip">全天可用 ' + allDay + '/12 节</span>' +
      (np && state.date === todayStr ? '<span class="d-chip">当前第 ' + np + ' 节</span>' : '') +
      '</div>' +
      '<div class="d-sec">全天节次</div>' + tl +
      '<div class="d-sec">连续空闲段</div>' +
      '<div class="gaps">' + gapHtml + '</div>' +
      '<div class="d-sec">说明</div>' +
      '<p class="note">空闲 = 教务系统里没有排课。临时借用、考试、社团活动不会体现在这里，' +
      '进楼前建议再看一眼门口告示。</p>';

    $('drawer').classList.add('open');
    $('drawer').setAttribute('aria-hidden', 'false');
    $('scrim').hidden = false;
  }

  function closeRoom() {
    $('drawer').classList.remove('open');
    $('drawer').setAttribute('aria-hidden', 'true');
    $('scrim').hidden = true;
  }

  /* ------------------------------------------------------------ 提示气泡 */
  var tip = $('tip');
  function showTip(target, x, y) {
    var row = target.closest('.row');
    if (!row) return;
    var room = findRoom(row.dataset.key);
    if (!room) return;
    var p = parseInt(target.dataset.p, 10);
    var P = periods()[p - 1];
    var free = isFree(room, p);
    tip.innerHTML = '<b>' + esc(room.name) + '</b><br>' +
      '第 ' + p + ' 节 <span class="tm">' + P.from + '–' + P.to + '</span><br>' +
      (free ? '<span class="ok">空闲</span>' : '<span class="no">有课 / 占用</span>');
    tip.hidden = false;
    var w = tip.offsetWidth, h = tip.offsetHeight;
    var left = Math.min(Math.max(x, w / 2 + 8), window.innerWidth - w / 2 - 8);
    var top = y - 10;
    if (top - h < 8) top = y + h + 22;
    tip.style.left = left + 'px';
    tip.style.top = top + 'px';
  }

  /* ------------------------------------------------------------ 交互 */
  function bind() {
    $('dateSel').addEventListener('change', function (e) {
      state.date = e.target.value;
      state.focus = null;
      ensureCampus();
      renderAll();
    });

    $('campusBar').addEventListener('click', function (e) {
      var tab = e.target.closest('.campus-tab');
      if (!tab) return;
      var c = tab.dataset.c;
      if (c === state.campus) return;
      state.campus = c;
      state.sel = defaultSelection(c);
      state.focus = null;
      renderCampusBar();
      renderPick();
      renderStrip();
      renderBoard();
      syncUrl();
    });

    $('pickChips').addEventListener('change', function (e) {
      var cb = e.target.closest('input[data-b]');
      if (!cb) return;
      var code = cb.dataset.b;
      if (cb.checked) state.sel[code] = true; else delete state.sel[code];
      renderPick();
      renderStrip();
      renderBoard();
      syncUrl();
    });

    document.querySelector('.pick-actions').addEventListener('click', function (e) {
      var btn = e.target.closest('button[data-act]');
      if (!btn) return;
      if (btn.dataset.act === 'all') {
        campusBuildings(state.campus).forEach(function (b) { state.sel[b.code] = true; });
      } else {
        state.sel = {};
        state.focus = null;
      }
      renderPick();
      renderStrip();
      renderBoard();
      syncUrl();
    });

    $('startSel').addEventListener('change', function (e) {
      state.s = parseInt(e.target.value, 10);
      if (state.e < state.s) state.e = state.s;
      syncRange();
    });
    $('endSel').addEventListener('change', function (e) {
      state.e = parseInt(e.target.value, 10);
      if (state.e < state.s) state.s = state.e;
      syncRange();
    });

    $('presets').addEventListener('click', function (e) {
      var b = e.target.closest('button');
      if (!b) return;
      if (b.dataset.now) {
        var np = nowPeriod();
        if (!np) return;
        setRange(np % 2 === 1 ? np : np - 1, np % 2 === 1 ? np + 1 : np);
        return;
      }
      setRange(parseInt(b.dataset.s, 10), parseInt(b.dataset.e, 10));
    });

    $('onlyFree').addEventListener('change', function (e) {
      state.onlyFree = e.target.checked;
      renderBoard();
      renderStrip();
      syncUrl();
    });

    var t;
    $('minSeats').addEventListener('input', function (e) {
      clearTimeout(t);
      var v = e.target.value;
      t = setTimeout(function () {
        state.minSeats = parseInt(v, 10) || 0;
        renderBoard();
      }, 180);
    });

    $('q').addEventListener('input', function (e) {
      clearTimeout(t);
      var v = e.target.value.trim();
      t = setTimeout(function () {
        state.q = v;
        renderBoard();
      }, 140);
    });

    $('strip').addEventListener('click', function (e) {
      var card = e.target.closest('.card');
      if (!card) return;
      state.focus = state.focus === card.dataset.b ? null : card.dataset.b;
      renderStrip();
      renderBoard();
      syncUrl();
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });

    $('board').addEventListener('click', function (e) {
      var floorBtn = e.target.closest('.floor');
      if (floorBtn) {
        var k = floorBtn.dataset.f;
        if (state.folded[k]) delete state.folded[k];
        else state.folded[k] = true;
        renderBoard();
        return;
      }
      var ax = e.target.closest('.ax');
      if (ax) {
        var p = parseInt(ax.dataset.p, 10);
        var a = p % 2 === 1 ? p : p - 1;
        if (state.s === a && state.e === a + 1) setRange(1, 12);
        else setRange(a, a + 1);
        return;
      }
      var name = e.target.closest('.rname');
      if (name) {
        openRoom(name.closest('.row').dataset.key);
        return;
      }
      var cell = e.target.closest('.c');
      if (cell) {
        openRoom(cell.closest('.row').dataset.key);
      }
    });

    $('board').addEventListener('mousemove', function (e) {
      var cell = e.target.closest('.c');
      if (!cell) { tip.hidden = true; return; }
      showTip(cell, e.clientX, e.clientY);
    });
    $('board').addEventListener('mouseleave', function () { tip.hidden = true; });

    $('drawerClose').addEventListener('click', closeRoom);
    $('scrim').addEventListener('click', closeRoom);
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') closeRoom();
    });

    $('csvBtn').addEventListener('click', exportCsv);
    $('shareBtn').addEventListener('click', shareView);
  }

  function setRange(s, e) {
    state.s = Math.max(1, Math.min(12, s));
    state.e = Math.max(state.s, Math.min(12, e));
    syncRange();
  }

  function syncRange() {
    $('startSel').value = state.s;
    $('endSel').value = state.e;
    var P = periods();
    var btn = document.querySelectorAll('#presets button');
    var matched = false;
    Array.prototype.forEach.call(btn, function (b) {
      if (b.dataset.now) return;
      var on = parseInt(b.dataset.s, 10) === state.s && parseInt(b.dataset.e, 10) === state.e;
      b.classList.toggle('is-on', on);
      if (on) matched = true;
    });
    document.querySelector('.now-chip').classList.toggle('is-on',
      !matched && nowPeriod() > 0 && state.s === state.e - 1 &&
      state.s === (nowPeriod() % 2 === 1 ? nowPeriod() : nowPeriod() - 1));
    document.title = '吉大空教室 · ' + state.date + ' · 第 ' +
      state.s + (state.e > state.s ? '–' + state.e : '') + ' 节';
    renderStrip();
    renderBoard();
    syncUrl();
  }

  /* ------------------------------------------------------------ 导出 */
  function exportCsv() {
    var P = periods();
    var head = ['校区', '楼栋', '教室', '座位', '类型', '所选时段可用'];
    for (var p = 1; p <= 12; p++) head.push('第' + p + '节(' + P[p - 1].from + ')');
    var lines = [head.join(',')];
    selectedBuildings().forEach(function (b) {
      if (state.focus && state.focus !== b.code) return;
      roomsOf(b.code).forEach(function (r) {
        if (state.q && shortName(r, b).toLowerCase().indexOf(state.q.toLowerCase()) < 0 &&
            r.name.toLowerCase().indexOf(state.q.toLowerCase()) < 0) return;
        if (state.minSeats && (r.seats || 0) < state.minSeats) return;
        if (state.onlyFree && !freeInRange(r)) return;
        var row = [b.campus || '', b.name, r.name, r.seats || '', r.kind || '',
          freeInRange(r) ? '是' : '否'];
        for (var p = 1; p <= 12; p++) {
          var inRange = p >= state.s && p <= state.e;
          row.push(!inRange ? '-' : (isFree(r, p) ? '空闲' : '占用'));
        }
        lines.push(row.join(','));
      });
    });
    var blob = new Blob(['\ufeff' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8' });
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = '空教室_' + state.date + '_第' + state.s + '-' + state.e + '节.csv';
    a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
  }

  /* ------------------------------------------------------------ 链接参数 */
  function readParams() {
    var out = {};
    try {
      var s = (location.search || '').replace(/^\?/, '');
      s.split('&').forEach(function (kv) {
        if (!kv) return;
        var i = kv.indexOf('=');
        if (i < 0) return;
        out[decodeURIComponent(kv.slice(0, i))] = decodeURIComponent(kv.slice(i + 1));
      });
    } catch (e) { /* file:// 下忽略 */ }
    return out;
  }

  function syncUrl() {
    try {
      var codes = selectedBuildings().map(function (b) { return b.code; }).join(',');
      var p = '?date=' + state.date + '&s=' + state.s + '&e=' + state.e +
        '&c=' + encodeURIComponent(state.campus) +
        (codes ? '&b=' + encodeURIComponent(codes) : '') +
        (state.focus ? '&f=' + encodeURIComponent(state.focus) : '') +
        (state.onlyFree ? '&only=1' : '');
      history.replaceState(null, '', p);
    } catch (e) { /* 某些环境不允许改写地址，忽略 */ }
  }

  /* ------------------------------------------------------------ 初始化 */
  function initSelects() {
    var P = periods();
    var opts = P.map(function (p) {
      return '<option value="' + p.n + '">第 ' + p.n + ' 节 ' + p.from + '</option>';
    }).join('');
    $('startSel').innerHTML = opts;
    $('endSel').innerHTML = opts;
  }

  function ensureCampus() {
    var list = campuses();
    if (!list.length) return;
    if (!campusOf(state.campus)) state.campus = list[0].code;
  }

  function renderAll() {
    if (!DATA.snapshots[state.date]) state.date = dates[0];
    ensureCampus();
    initSelects();
    renderDates();
    renderStamp();
    renderBanner();
    renderCampusBar();
    renderPick();
    syncRange();
  }

  state.date = DATA.snapshots[todayStr] ? todayStr : dates[0];
  state.campus = (campuses()[0] || {}).code || null;
  state.sel = defaultSelection(state.campus);

  try {
    var q = readParams();
    if (q.date && DATA.snapshots[q.date]) state.date = q.date;
    if (q.c && campusOf(q.c)) state.campus = q.c;
    state.sel = defaultSelection(state.campus);

    if (q.b) {
      var want = q.b.split(',').map(function (x) { return x.trim(); }).filter(Boolean);
      var sel = {};
      want.forEach(function (token) {
        if (buildingOf(token)) { sel[token] = true; return; }
        // 兼容老链接：用楼名指定
        campusBuildings(state.campus).forEach(function (b) {
          if (b.name === token) sel[b.code] = true;
        });
      });
      state.sel = sel;
    }
    if (q.f && buildingOf(q.f)) state.focus = q.f;
    if (q.s) state.s = Math.max(1, Math.min(12, parseInt(q.s, 10) || 1));
    if (q.e) state.e = Math.max(state.s, Math.min(12, parseInt(q.e, 10) || 12));
    if (q.only === '1') state.onlyFree = true;

    bind();
    $('onlyFree').checked = state.onlyFree;
    renderAll();
    if (q.room) {
      var bc = String(q.room).split('|')[0];
      openRoom(q.room);
    }
    setTimeout(function () { boot.classList.add('gone'); }, 60);
  } catch (err) {
    boot.innerHTML = '<div class="empty"><b>页面初始化失败</b>' +
      esc(err && err.message ? err.message : err) + '</div>';
    if (window.console) console.error(err);
  }
})();
