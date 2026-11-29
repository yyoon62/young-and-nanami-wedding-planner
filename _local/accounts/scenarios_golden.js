// Regenerates scenarios_golden.json from the public house-plan page's own JavaScript (Node is needed only here,
// never at test time):  node scenarios_golden.js PATH/TO/house-plan/index.html > scenarios_golden.json
// Inputs are the page's placeholders; no household data.
const fs = require('fs');
const text = fs.readFileSync(process.argv[2], 'utf8');
const script = text.match(/<script>([\s\S]*?)<\/script>/g).pop().replace(/<\/?script>/g, '');
const head = script.slice(0, script.indexOf('/* ---------- DOM helpers'));
const api = new Function(head + ';const st={};CONFIG.forEach(g=>g.items.forEach(i=>st[i.id]=i.value));'
  + 'return {st, compute, setHZ: x => { HZ = x; }};')();
const cases = [
  ['defaults', {}, 120],
  ['expensive_house_high_rate_low_down', { price: 2400000, down: 5, rate: 9, take: 35000, liquid: 600000 }, 360],
  ['cheap_house_big_down_low_rate', { price: 450000, down: 40, rate: 4, close: 1 }, 60],
  ['no_children', { kids: 0 }, 240],
  ['one_child_zero_rate', { kids: 1, rate: 0, ret: 0, appr: 0 }, 120],
  ['two_children_job_loss', { kids: 2, jobon: 1, jobm: 20, jobdur: 36, joblost: 12000 }, 120],
  ['month_zero_wedding_and_buy', { wedm: 0, buym: 0, childm: 0 }, 120],
  ['buy_at_horizon_edge', { buym: 60, wedm: 59 }, 60],
  ['buy_beyond_horizon', { buym: 120, childm: 120 }, 60],
  ['cash_goes_negative', { liquid: 20000, take: 9000, wed: 150000 }, 120],
  ['small_down_pmi', { down: 10, price: 900000 }, 120],
];
const keep = [];
for (let m = 0; m <= 360; m += 6) keep.push(m);
const out = cases.map(([name, over, hz]) => {
  const v = { ...api.st, ...over };
  api.setHZ(hz);
  const r = api.compute(v);
  const pick = a => keep.map(m => +a[m].toFixed(2));
  return {
    name, inputs: v, hz,
    scalars: { cash: r.cash, housingAtBuy: r.housingAtBuy, priceAtBuy: r.priceAtBuy, loanAtBuy: r.loanAtBuy,
               lowAfter: r.lowAfter, lowMonth: r.lowMonth, reserve: r.reserve },
    months: keep,
    liquid: pick(r.liquid), equity: pick(r.equity), retire: pick(r.retire), total: pick(r.total),
    save: pick(r.save), events: r.events.map(e => ({ m: e.m, name: e.name })),
  };
});
process.stdout.write(JSON.stringify(out, null, 1) + '\n');
