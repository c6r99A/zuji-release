'use strict';
// bill_daily_json.js — 日账+余额，直接用腾讯云计费 API（TC3 自签，无 SDK 依赖）
// 用法: node bill_daily_json.js [YYYY-MM-DD]
// 产出: $AUDIT_DIR/费用-日账-YYYYMMDD.json（默认 ./collab/audit）
// 云端化改动：输出目录改为环境变量 AUDIT_DIR，凭据从 COS_SECRET_ID / COS_SECRET_KEY 注入。
const crypto = require('crypto'), https = require('https'), fs = require('fs'), path = require('path');
const ID = process.env.COS_SECRET_ID;
const KEY = process.env.COS_SECRET_KEY;

function call(action, payload) {
  return new Promise((resolve) => {
    const host = 'billing.tencentcloudapi.com', body = JSON.stringify(payload);
    const now = Math.floor(Date.now() / 1000), date = new Date(now * 1000).toISOString().slice(0, 10);
    const ct = 'application/json; charset=utf-8';
    const ch = `content-type:${ct}\nhost:${host}\nx-tc-action:${action.toLowerCase()}\n`;
    const sh = 'content-type;host;x-tc-action';
    const cr = `POST\n/\n\n${ch}\n${sh}\n` + crypto.createHash('sha256').update(body).digest('hex');
    const scope = `${date}/billing/tc3_request`;
    const sts = `TC3-HMAC-SHA256\n${now}\n${scope}\n` + crypto.createHash('sha256').update(cr).digest('hex');
    const h = (k, m) => crypto.createHmac('sha256', k).update(m).digest();
    const sg = h(h(h('TC3' + KEY, date), 'billing'), 'tc3_request');
    const auth = `TC3-HMAC-SHA256 Credential=${ID}/${scope}, SignedHeaders=${sh}, Signature=${crypto.createHmac('sha256', sg).update(sts).digest('hex')}`;
    const req = https.request({ hostname: host, path: '/', method: 'POST', headers: {
      Authorization: auth, 'Content-Type': ct, Host: host, 'X-TC-Action': action,
      'X-TC-Timestamp': String(now), 'X-TC-Version': '2018-07-09' } },
      (res) => { let d = ''; res.on('data', c => d += c); res.on('end', () => resolve(d)); });
    req.on('error', e => resolve('ERR ' + e.message)); req.write(body); req.end();
  });
}

async function monthRows(month) {
  const seen = new Set(); const out = [];
  for (let off = 0; off < 9000; off += 300) {
    const r = JSON.parse(await call('DescribeBillDetail', { Month: month, Offset: off, Limit: 300, NeedRecordNum: 1 }));
    if (r.Response && r.Response.Error) { console.log('ERR', JSON.stringify(r.Response.Error)); return out; }
    const ds = r.Response.DetailSet || [];
    for (const it of ds) {
      const k = [it.ResourceId, it.FeeBeginTime, it.PayTime, (it.ComponentSet || []).map(c => c.ItemCodeName + c.RealCost).join('|')].join('#');
      if (!seen.has(k)) { seen.add(k); out.push(it); }
    }
    if (ds.length < 300) break;
  }
  return out;
}

(async () => {
  const target = process.argv[2] || new Date(Date.now() - 864e5).toISOString().slice(0, 10);
  const month = target.slice(0, 7);
  const bal = JSON.parse(await call('DescribeAccountBalance', {}));
  const balanceFen = bal.Response ? Number(bal.Response.RealBalance || 0) : null;
  const rows = await monthRows(month);
  const out = { date: target, month, total_yuan: 0, total_fen: 0, by_product: {}, by_bucket: {}, items: {},
                balance_fen: balanceFen, balance_yuan: balanceFen === null ? null : balanceFen / 100,
                fetched_at: new Date().toISOString().replace(/\.\d+Z$/, 'Z') };
  const bp = {}, bb = {}, bi = {};
  let total = 0;
  for (const it of rows) {
    if ((it.FeeBeginTime || '').slice(0, 10) !== target) continue;
    const prod = it.BusinessCodeName || '', rid = it.ResourceId || '';
    for (const c of (it.ComponentSet || [])) {
      const amt = parseFloat(c.RealCost || 0) || 0;
      bp[prod] = (bp[prod] || 0) + amt;
      bb[rid] = (bb[rid] || 0) + amt;
      bi[rid] = bi[rid] || {};
      const nm = c.ItemCodeName || '-';
      bi[rid][nm] = (bi[rid][nm] || 0) + amt;
      total += amt;
    }
  }
  out.by_product = bp; out.by_bucket = bb; out.items = bi;
  out.total_yuan = +total.toFixed(6); out.total_fen = +(total * 100).toFixed(2);
  const dir = process.env.AUDIT_DIR || path.join(__dirname, '..', 'collab', 'audit');
  fs.mkdirSync(dir, { recursive: true });
  const p = path.join(dir, '费用-日账-' + target.replace(/-/g, '') + '.json');
  fs.writeFileSync(p, JSON.stringify(out, null, 1), 'utf8');
  console.log(JSON.stringify({ ok: true, date: target, total_fen: out.total_fen, balance_fen: balanceFen, file: p }));
})();
