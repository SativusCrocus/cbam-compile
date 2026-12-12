"use strict";
// Original browser scenario model, retained; embedded inputs are not validated regulatory data.
    const CBAM_FACTOR = { 2026: 0.975, 2027: 0.950, 2028: 0.900 };
    const ETS_PRICES = {
      2026: { Q1: 75.36, Q2: 75.28, Q3: 82.32, Q4: 82.32 },
      2027: { Q1: 85.40, Q2: 86.10, Q3: 87.50, Q4: 89.00 }
    };

    const ANNEX_I = {
      '73181595': { sector: 'iron_steel', indirect: false, fert: false, noCliffEx: false, bmStar: 1.370, bm: 1.480 },
      '73181692': { sector: 'iron_steel', indirect: false, fert: false, noCliffEx: false, bmStar: 1.370, bm: 1.480 },
      '72081000': { sector: 'iron_steel', indirect: false, fert: false, noCliffEx: false, bmStar: 1.370, bm: 1.450 },
      '72104900': { sector: 'iron_steel', indirect: false, fert: false, noCliffEx: false, bmStar: 1.420, bm: 1.510 },
      '73089059': { sector: 'iron_steel', indirect: false, fert: false, noCliffEx: false, bmStar: 1.370, bm: 1.460 },
      '76011000': { sector: 'aluminium',  indirect: false, fert: false, noCliffEx: false, bmStar: 1.464, bm: 1.514 },
      '76012020': { sector: 'aluminium',  indirect: false, fert: false, noCliffEx: false, bmStar: 1.464, bm: 1.514 },
      '76042910': { sector: 'aluminium',  indirect: false, fert: false, noCliffEx: false, bmStar: 1.520, bm: 1.580 },
      '76061220': { sector: 'aluminium',  indirect: false, fert: false, noCliffEx: false, bmStar: 1.520, bm: 1.580 },
      '25232900': { sector: 'cement',     indirect: true,  fert: false, noCliffEx: false, bmStar: 0.693, bm: 0.722 },
      '31021010': { sector: 'fertilisers',indirect: true,  fert: true,  noCliffEx: false, bmStar: 1.570, bm: 1.622 },
      '27160000': { sector: 'electricity',indirect: true,  fert: false, noCliffEx: true,  bmStar: 0.000, bm: 0.000 },
      '28041000': { sector: 'hydrogen',   indirect: false, fert: false, noCliffEx: true,  bmStar: 6.840, bm: 6.840 }
    };

    const DEFAULTS = {
      '73181595': { VN: [3.42, 0.62], CN: [3.15, 0.58], IN: [3.85, 0.74], TR: [2.18, 0.42], OTHER: [3.28, 0.61] },
      '73181692': { VN: [3.36, 0.60], CN: [3.10, 0.56], OTHER: [3.22, 0.59] },
      '72081000': { TR: [1.95, 0.31], IN: [3.12, 0.48], CN: [2.48, 0.39], GB: [1.82, 0.24], OTHER: [2.56, 0.40] },
      '72104900': { IN: [3.34, 0.52], VN: [2.98, 0.46], OTHER: [2.84, 0.45] },
      '73089059': { TR: [2.12, 0.38], OTHER: [2.65, 0.44] },
      '76011000': { AE: [1.92, 4.10], NO: [1.52, 0.28], IS: [1.55, 0.25], IN: [2.48, 12.80], OTHER: [2.35, 8.40] },
      '76012020': { AE: [1.96, 4.15], OTHER: [2.40, 8.50] },
      '76042910': { TR: [2.45, 5.10], OTHER: [2.75, 8.90] },
      '76061220': { CN: [2.62, 10.90], OTHER: [2.72, 8.80] },
      '25232900': { TR: [0.74, 0.09], MA: [0.78, 0.11], OTHER: [0.82, 0.12] },
      '31021010': { EG: [1.62, 0.18], OTHER: [1.88, 0.24] },
      '27160000': { RS: [0.72, 0.00], OTHER: [0.55, 0.00] },
      '28041000': { MA: [9.40, 0.00], OTHER: [10.40, 0.00] }
    };

    const O3CI_ACTUALS = {
      'Demo VN Supplier A|73181595|VN': { direct: 1.62, indirect: 0.41, works: 'Demo VN Manufacturing Works', id: 'DEMO-O3CI-VN-001' },
      'Demo AE Supplier C|76011000|AE': { direct: 1.84, indirect: 3.95, works: 'Demo AE Aluminium Works', id: 'DEMO-O3CI-AE-002' },
      'Demo NO Supplier D|76011000|NO': { direct: 1.46, indirect: 0.22, works: 'Demo NO Aluminium Works', id: 'DEMO-O3CI-NO-003' }
    };

    const ART9_CARBON_PRICE = { GB: 48.50, KR: 8.20, CN: 11.40, TR: 6.50, CA: 54.00, ZA: 9.80 };

    const SAMPLE_400T_ROWS = [
      { eori: 'DEMO-EORI-000001', yCode: 'Y137', cn: '73181595', mass: 32.5,  origin: 'VN', date: '2026-02-18', proc: '40',   mrn: 'DEMO-MRN-009182', supplier: 'Demo VN Supplier A' },
      { eori: 'DEMO-EORI-000001', yCode: 'Y137', cn: '72081000', mass: 45.0,  origin: 'TR', date: '2026-02-18', proc: '71',   mrn: 'DEMO-MRN-009182', supplier: 'Demo TR Supplier B' },
      { eori: 'DEMO-EORI-000001', yCode: 'Y137', cn: '73181595', mass: 14.2,  origin: 'VN', date: '2026-02-18', proc: '4051', mrn: 'DEMO-MRN-009182', supplier: 'Demo VN Supplier A' },
      { eori: 'DEMO-EORI-000001', yCode: 'Y128', cn: '73181595', mass: 210.5, origin: 'VN', date: '2026-04-12', proc: '40',   mrn: 'DEMO-MRN-014209', supplier: 'Demo VN Supplier A' },
      { eori: 'DEMO-EORI-000001', yCode: 'Y128', cn: '76011000', mass: 48.0,  origin: 'AE', date: '2026-05-09', proc: '40',   mrn: 'DEMO-MRN-018831', supplier: 'Demo AE Supplier C' },
      { eori: 'DEMO-EORI-000001', yCode: 'Y128', cn: '76011000', mass: 35.0,  origin: 'NO', date: '2026-06-15', proc: '40',   mrn: 'DEMO-MRN-022104', supplier: 'Demo NO Supplier D' },
      { eori: 'DEMO-EORI-000001', yCode: 'Y128', cn: '72081000', mass: 62.0,  origin: 'TR', date: '2026-07-22', proc: 'T1',   mrn: 'DEMO-MRN-029411', supplier: 'Demo TR Supplier B' },
      { eori: 'DEMO-EORI-000001', yCode: 'Y128', cn: '73181595', mass: 95.0,  origin: 'VN', date: '2026-08-19', proc: '40',   mrn: 'DEMO-MRN-033812', supplier: 'Demo VN Supplier A' }
    ];

    function isCliffEligibleProc(proc) {
      const p = String(proc || '').trim().toUpperCase();
      return ['40', '4000', '42', '4200', '4051', 'RELEASE_FOR_FREE_CIRCULATION', 'INWARD_PROCESSING_DISCHARGE'].includes(p);
    }

    function isAnnexIIIExempt(origin, year) {
      const c = String(origin || '').trim().toUpperCase();
      if (['CH', 'LI', 'DE-BUS', 'DE-HEL', 'IT-LIV', 'ES-CEU', 'ES-MEL'].includes(c)) return true;
      if (['NO', 'IS'].includes(c)) return year <= 2026; // Jan 1 2027 Norway/Iceland shift
      return false;
    }

    function quarterFromDate(dateStr) {
      const m = parseInt((dateStr || '2026-01-01').slice(5, 7), 10) || 1;
      if (m <= 3) return 'Q1';
      if (m <= 6) return 'Q2';
      if (m <= 9) return 'Q3';
      return 'Q4';
    }

    function computeLine(row, year, mode) {
      const scope = ANNEX_I[row.cn];
      if (!Object.hasOwn(ANNEX_I, row.cn)) return null;
      const exempt = isAnnexIIIExempt(row.origin, year);
      const cliffProc = isCliffEligibleProc(row.proc);
      const q = quarterFromDate(row.date);
      const etsPrice = (ETS_PRICES[year] || ETS_PRICES[2027])[q];
      const factor = CBAM_FACTOR[year] ?? 0.90;

      if (exempt || !cliffProc) {
        return { scope, exempt, cliffProc, q, etsPrice, netCerts: 0, netEur: 0, chargeableTco2: 0 };
      }

      const cnDefaults = DEFAULTS[row.cn] || { OTHER: [2.5, 0.4] };
      const [defDir, defInd] = cnDefaults[row.origin] || cnDefaults.OTHER;
      const markup = scope.fert ? 0.01 : (year <= 2026 ? 0.10 : 0.20);

      let seeAfterMarkup = 0;
      let bm = scope.bmStar;

      if (mode === 'DEFAULT') {
        const ind = scope.indirect ? defInd : 0;
        seeAfterMarkup = (defDir + ind) * (1 + markup);
        bm = scope.bmStar;
      } else {
        const key = `${row.supplier}|${row.cn}|${row.origin}`;
        const o3 = state.demo ? O3CI_ACTUALS[key] : undefined;
        const actDir = o3 ? o3.direct : defDir * (scope.sector === 'iron_steel' ? 0.55 : 0.90);
        const actInd = scope.indirect ? (o3 ? o3.indirect : defInd * 0.85) : 0;
        seeAfterMarkup = actDir + actInd;
        bm = scope.bm;
      }

      const netPerT = Math.max(0, seeAfterMarkup - (factor * bm));
      const chargeableTco2 = netPerT * row.mass;
      const art9Price = Object.hasOwn(ART9_CARBON_PRICE,row.origin) ? ART9_CARBON_PRICE[row.origin] : 0;
      const creditCerts = art9Price > 0 ? Math.min(chargeableTco2, (art9Price * chargeableTco2) / etsPrice) : 0;
      const netCerts = Math.max(0, chargeableTco2 - creditCerts);
      const netEur = netCerts * etsPrice;

      return { scope, exempt, cliffProc, q, etsPrice, netCerts, netEur, chargeableTco2 };
    }

    function computePortfolio() {
      const year = state.year;
      const hurdle = state.hurdleMode === 'SOLO_VERIFICATION' ? 20000 : 5000;

      let cliffEligibleMass = 0;
      let specialProcMass = 0;
      let annexIIIMass = 0;
      let elecH2Mass = 0;

      const clusterMap = new Map();
      const qTotals = {
        Q1: { mass: 0, certs: 0 },
        Q2: { mass: 0, certs: 0 },
        Q3: { mass: 0, certs: 0 },
        Q4: { mass: 0, certs: 0 }
      };

      for (const row of state.rows) {
        const def = computeLine(row, year, 'DEFAULT');
        if (!def) continue;
        const act = computeLine(row, year, 'ACTUAL');

        if (def.exempt) {
          annexIIIMass += row.mass;
          continue;
        }
        if (!def.cliffProc) {
          specialProcMass += row.mass;
          continue;
        }
        if (def.scope.noCliffEx) {
          elecH2Mass += row.mass;
        } else {
          cliffEligibleMass += row.mass;
        }

        const key = JSON.stringify([row.supplier,row.cn,row.origin]);
        if (!clusterMap.has(key)) {
          clusterMap.set(key, {
            key,
            supplier: row.supplier,
            cn: row.cn,
            origin: row.origin,
            sector: def.scope.sector,
            mass: 0,
            defaultEur: 0,
            actualEur: 0,
            qList: []
          });
        }
        const c = clusterMap.get(key);
        c.mass += row.mass;
        c.defaultEur += def.netEur;
        c.actualEur += act.netEur;
        c.qList.push({ q: def.q, mass: row.mass, defCerts: def.netCerts, actCerts: act.netCerts });
      }

      const clusters = Array.from(clusterMap.values()).map(c => {
        const grossSavings = c.defaultEur - c.actualEur;
        const netRoi = grossSavings - hurdle;
        const decision = netRoi > 0 ? 'PURSUE_O3CI_ACTUAL' : 'LOCK_TO_DEFAULT';
        return {
          ...c,
          grossSavings,
          savingsPerT: c.mass > 0 ? grossSavings / c.mass : 0,
          netRoi,
          decision
        };
      }).sort((a, b) => b.netRoi - a.netRoi);

      // Build quarterly hedge ledger using optimal post-arbitrage certificates (actual for PURSUE, default for LOCK)
      for (const c of clusters) {
        for (const item of c.qList) {
          qTotals[item.q].mass += item.mass;
          qTotals[item.q].certs += (c.decision === 'PURSUE_O3CI_ACTUAL' ? item.actCerts : item.defCerts);
        }
      }

      const hedgeRatio = year >= 2027 ? 0.50 : 0.00;
      let cumCerts = 0;
      let prevReq = 0;
      const hedgeRows = ['Q1', 'Q2', 'Q3', 'Q4'].map(q => {
        cumCerts += qTotals[q].certs;
        const req = cumCerts * hedgeRatio;
        const inc = Math.max(0, req - prevReq);
        prevReq = req;
        const ets = (ETS_PRICES[year] || ETS_PRICES[2027])[q];
        return {
          year,
          q,
          mass: qTotals[q].mass,
          qCerts: qTotals[q].certs,
          cumCerts,
          hedgeRatio,
          req,
          inc,
          ets,
          reserveEur: req * ets
        };
      });

      const totalDefault = clusters.reduce((s, c) => s + c.defaultEur, 0);
      const totalGrossSavings = clusters.filter(c => c.decision === 'PURSUE_O3CI_ACTUAL').reduce((s, c) => s + c.grossSavings, 0);
      const totalNetRoi = clusters.filter(c => c.decision === 'PURSUE_O3CI_ACTUAL').reduce((s, c) => s + c.netRoi, 0);

      state.lastComputed = {
        year, hurdle, cliffEligibleMass, specialProcMass, annexIIIMass, elecH2Mass,
        clusters, hedgeRows, totalDefault, totalGrossSavings, totalNetRoi
      };

      return state.lastComputed;
    }

const state={rows:[],year:2026,hurdleMode:'SHARED_O3CI',demo:false,label:'No dataset',lastComputed:null,rejected:0};
const $=id=>document.getElementById(id);
const eur=n=>new Intl.NumberFormat('en-IE',{style:'currency',currency:'EUR',maximumFractionDigits:2}).format(n);
const num=(n,d=1)=>Number(n).toLocaleString('en-IE',{maximumFractionDigits:d,minimumFractionDigits:d});
const put=(id,v)=>{$(id).textContent=v};
function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;}
function notify(message,error=false){const t=$('toast');t.textContent=message;t.classList.toggle('error',error);t.hidden=false;clearTimeout(notify.timer);notify.timer=setTimeout(()=>t.hidden=true,4500);}
function drawBars(id,items,format){const host=$(id);host.replaceChildren();if(!items.length){host.append(el('p','subtle','No eligible data in this scenario.'));return;}const max=Math.max(1,...items.flatMap(x=>[x.a,x.b]));for(const item of items){const row=el('div','chart-row');row.append(el('div','chart-label',item.label));for(const [idx,v] of [item.a,item.b].entries()){const line=el('div','bar-line'),track=el('div','bar-track'),bar=el('div','bar'+(idx?' actual':''));bar.style.width=`${Math.max(0,v/max*100)}%`;track.append(bar);line.append(track,el('span','bar-value',format(v)));row.append(line);}host.append(row);}}
function renderSuppliers(){const body=$('supplierBody');body.replaceChildren();const search=$('supplierSearch').value.trim().toLowerCase(),filter=$('decisionFilter').value;const list=state.lastComputed.clusters.filter(c=>`${c.supplier} ${c.cn} ${c.origin}`.toLowerCase().includes(search)&&(filter==='all'||filter===c.decision));if(!list.length){const tr=el('tr'),td=el('td','subtle','No matching supplier clusters.');td.colSpan=6;tr.append(td);body.append(tr);return;}for(const c of list){const tr=el('tr'),first=el('td','',c.supplier);first.append(el('small','',`${c.cn} · ${c.origin}`));tr.append(first,el('td','',num(c.mass,2)+' t'),el('td','',eur(c.defaultEur)),el('td','',eur(c.actualEur)),el('td',c.netRoi>0?'positive':'negative',eur(c.netRoi)));const cell=el('td'),p=el('span','pill '+(c.netRoi>0?'good':'warn'),c.netRoi>0?'Explore verification':'Default scenario');cell.append(p);tr.append(cell);body.append(tr);}}
function render(){const d=computePortfolio(),unsupported=state.rows.filter(r=>!Object.hasOwn(ANNEX_I,r.cn));put('datasetLabel',state.label);put('datasetDetail',`${state.rows.length} accepted rows · ${new Set(state.rows.map(r=>r.eori)).size} importer(s) · ${state.demo?'fictional sample':'local input'}`);put('defaultExposure',eur(d.totalDefault));put('grossSavings',eur(d.totalGrossSavings));put('netRoi',eur(d.totalNetRoi));put('eligibleMass',num(d.cliffEligibleMass)+' t');put('savingsDetail',`${d.totalDefault?num(100*d.totalGrossSavings/d.totalDefault):'0.0'}% modeled reduction`);const ratio=Math.max(0,Math.min(1,d.cliffEligibleMass/50));const percentages=[d.totalDefault?100:0,d.totalDefault?100*d.totalGrossSavings/d.totalDefault:0,d.totalDefault?100*d.totalNetRoi/d.totalDefault:0,ratio*100];document.querySelectorAll('.micro i').forEach((b,i)=>b.style.width=`${Math.max(0,Math.min(100,percentages[i]))}%`);$('gaugeArc').setAttribute('stroke-dashoffset',String(298.45*(1-ratio)));const status=$('thresholdStatus');const flag=d.cliffEligibleMass>=50||d.elecH2Mass>0,watch=d.cliffEligibleMass>=25;status.className='pill '+(!state.rows.length?'':flag?'bad':watch?'warn':'good');status.textContent=!state.rows.length?'NO DATA':flag?'REVIEW REQUIRED':watch?'WATCH':'BELOW MODEL LIMIT';$('gaugeArc').setAttribute('stroke',flag?'var(--red)':watch?'var(--amber)':'var(--accent)');put('gaugeMass',num(d.cliffEligibleMass)+' t');put('specialMass',num(d.specialProcMass)+' t');put('exemptMass',num(d.annexIIIMass)+' t');put('energyMass',num(d.elecH2Mass)+' t');put('thresholdAdvice',!state.rows.length?'Import a dataset to begin.':flag?'The embedded model flags a threshold or electricity/hydrogen exposure. Verify declarant requirements independently.':watch?'Approaching the modeled threshold; review your import portfolio.':'Below the modeled threshold. This does not establish a legal exemption.');put('dataQuality',`${unsupported.length} unsupported CN row(s) excluded (${num(unsupported.reduce((s,r)=>s+r.mass,0))} t); ${state.rejected} invalid row(s) rejected. Unknown codes are not confirmed exemptions.`);drawBars('costChart',d.clusters.map(c=>({label:`${c.supplier} · ${c.cn} ${c.origin}`,a:c.defaultEur,b:c.actualEur})),eur);drawBars('hedgeChart',d.hedgeRows.map(r=>({label:`${r.year} / ${r.q}`,a:r.cumCerts,b:r.req})),v=>num(v));renderSuppliers();const body=$('hedgeBody');body.replaceChildren();for(const r of d.hedgeRows){const tr=el('tr');for(const v of [r.q,num(r.mass),num(r.cumCerts),num(r.req),eur(r.reserveEur)])tr.append(el('td','',v));body.append(tr);}for(const id of ['memoBtn','hedgeCsvBtn','xmlBtn','jsonBtn'])$(id).disabled=!state.rows.length;}
// RFC-style CSV quoting, escaped quotes and embedded line breaks; fail closed on malformed quoting.
function csvRows(text){const rows=[];let row=[],field='',quoted=false,closed=false;const finish=()=>{row.push(field);field='';closed=false;};for(let i=0;i<text.length;i++){const c=text[i];if(quoted){if(c==='"'){if(text[i+1]==='"'){field+='"';i++;}else{quoted=false;closed=true;}}else field+=c;continue;}if(c===','){finish();continue;}if(c==='\n'||c==='\r'){if(c==='\r'&&text[i+1]==='\n')i++;finish();if(row.some(x=>x.trim()))rows.push(row);row=[];continue;}if(c==='"'&&!field&&!closed){quoted=true;continue;}if(closed||c==='"')throw Error('Malformed CSV quotation.');field+=c;}if(quoted)throw Error('Unclosed CSV quote.');finish();if(row.some(x=>x.trim()))rows.push(row);return rows;}
function normalize(raw){const mass=Number(raw.mass),cn=String(raw.cn||'').replace(/\s/g,''),origin=String(raw.origin||'').trim().toUpperCase(),date=String(raw.date||'').trim(),eori=String(raw.eori||'').trim().toUpperCase(),proc=String(raw.proc||'').trim().toUpperCase();if(!eori||!/^\d{8}$/.test(cn)||!Number.isFinite(mass)||mass<=0||mass>1e9||!/^[A-Z]{2}(?:-[A-Z]{3})?$/.test(origin)||!/^\d{4}-\d{2}-\d{2}$/.test(date)||Number.isNaN(Date.parse(date))||new Date(date).toISOString().slice(0,10)!==date||!proc)return null;return{eori,cn,origin,date,mass,proc,yCode:String(raw.yCode||''),mrn:String(raw.mrn||''),supplier:String(raw.supplier||'Unspecified supplier').trim().slice(0,200)||'Unspecified supplier'};}
function parseCsv(text){const [head,...rows]=csvRows(text.replace(/^\uFEFF/,''));if(!head)throw Error('Empty CSV.');const h=head.map(x=>x.trim().toLowerCase());for(const name of ['eori','cn_code_8','country_of_origin','declaration_date','customs_procedure'])if(!h.includes(name))throw Error(`Missing required column: ${name}`);if(!h.includes('net_mass_tonnes')&&!h.includes('net_mass_kg'))throw Error('Missing mass column.');return rows.map(r=>{if(r.length!==h.length)return null;const o=Object.fromEntries(h.map((k,i)=>[k,r[i]]));return normalize({eori:o.eori,cn:o.cn_code_8,origin:o.country_of_origin,date:o.declaration_date,proc:o.customs_procedure,mass:o.net_mass_tonnes?.trim()?Number(o.net_mass_tonnes):Number(o.net_mass_kg)/1000,yCode:o.cbam_account_or_y_code,mrn:o.mrn,supplier:o.supplier_name});});}
function parseXml(text){if(/<!DOCTYPE|<!ENTITY/i.test(text))throw Error('XML DTD/entity declarations are not accepted.');const doc=new DOMParser().parseFromString(text,'application/xml');if(doc.querySelector('parsererror'))throw Error('Invalid XML.');const get=(root,...tags)=>{for(const t of tags){const v=root.getElementsByTagNameNS('*',t)[0]?.textContent?.trim();if(v)return v;}return '';};const eori=get(doc,'ImporterEORI','EORI','DeclarantEORI'),date=get(doc,'DatumAnnahme','DeclarationDate','AcceptanceDate'),mrn=get(doc,'MRN','LRN','NumeroDUA');return [...doc.querySelectorAll('*')].filter(n=>['Position','GoodsShipmentItem','GoodsItem','Partida'].includes(n.localName)).map(n=>normalize({eori,cn:get(n,'Warennummer','CNCode','CommodityCode'),origin:get(n,'Ursprungsland','CountryOfOrigin'),date:get(n,'DeclarationDate')||date,proc:get(n,'Verfahren','CustomsProcedure','ProcedureCode'),mass:get(n,'NetMassTonnes')||Number(get(n,'Eigenmasse','NetMassKg','NetMass'))/1000,yCode:get(n,'YCode','CBAMCode'),mrn,supplier:get(n,'Lieferant','SupplierName','ExporterName')}));}
let intakeToken=0;
async function loadFile(file){if(!file)return;const token=++intakeToken;try{if(file.size>10*1024*1024)throw Error('File exceeds 10 MB.');if(!/\.(csv|xml)$/i.test(file.name))throw Error('Choose a CSV or XML file.');const text=await file.text();if(token!==intakeToken)return;const all=/\.xml$/i.test(file.name)?parseXml(text):parseCsv(text),valid=all.filter(Boolean);if(!valid.length)throw Error('No valid customs lines. Check the sample schema.');if(new Set(valid.map(r=>r.eori)).size!==1)throw Error('Use one importer EORI per file to avoid aggregating thresholds across importers.');state.rows=valid;state.rejected=all.length-valid.length;state.demo=false;state.label=file.name;put('uploadFeedback',`${valid.length} rows loaded · ${state.rejected} rejected`);render();notify('Local import complete. Review data-quality exclusions.');}catch(e){if(token!==intakeToken)return;put('uploadFeedback',e.message);notify(e.message,true);}finally{$('fileInput').value='';}}
function download(name,content,type='text/plain;charset=utf-8'){const url=URL.createObjectURL(new Blob([content],{type}));const a=el('a');a.href=url;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}
const csvCell=v=>'"'+String(v).replace(/"/g,'""')+'"';
function sampleCSV(){return ['eori,cbam_account_or_y_code,cn_code_8,net_mass_tonnes,country_of_origin,declaration_date,customs_procedure,mrn,supplier_name',...SAMPLE_400T_ROWS.map(r=>[r.eori,r.yCode,r.cn,r.mass,r.origin,r.date,r.proc,r.mrn,r.supplier].map(csvCell).join(','))].join('\n');}
function sample(){intakeToken++;state.rows=SAMPLE_400T_ROWS.map(r=>({...r}));state.demo=true;state.rejected=0;state.label='Fictional steel & aluminium sample';put('uploadFeedback','');render();notify('Fictional sample loaded.');}
function clear(){intakeToken++;state.rows=[];state.demo=false;state.rejected=0;state.label='No dataset';put('uploadFeedback','');$('supplierSearch').value='';$('decisionFilter').value='all';render();notify('Workspace data cleared.');}
function report(){const d=state.lastComputed;return {type:'illustrative-cbam-scenario',warning:'Unverified embedded model; not an official declaration, verified emissions or sealed evidence archive.',scenarioYear:d.year,fictionalSample:state.demo,rejectedRows:state.rejected,unsupportedRows:state.rows.filter(r=>!Object.hasOwn(ANNEX_I,r.cn)).length,results:d};}
function memo(){const d=state.lastComputed;return `CBAM SCENARIO MEMO — ${d.year}\nIllustrative estimates only; actuals and rates unverified.\n\nDefault exposure: ${eur(d.totalDefault)}\nEstimated net opportunity: ${eur(d.totalNetRoi)}\nModel eligible mass: ${num(d.cliffEligibleMass)} t\n\n`+d.clusters.map(c=>`${c.supplier} | ${c.cn} ${c.origin}\nDefault ${eur(c.defaultEur)} | Estimated actual ${eur(c.actualEur)} | Net ROI ${eur(c.netRoi)}\nPriority: ${c.netRoi>0?'Explore verification':'Default scenario'}\n`).join('\n');}
let dialogFile='output.txt';function openText(title,content,filename){put('dialogTitle',title);put('dialogContent',content);dialogFile=filename;$('textDialog').showModal();}
$('sampleBtn').addEventListener('click',sample);$('resetBtn').addEventListener('click',clear);$('year').addEventListener('change',e=>{state.year=Number(e.target.value);render();});$('hurdle').addEventListener('change',e=>{state.hurdleMode=e.target.value;render();});$('themeBtn').addEventListener('click',()=>{document.documentElement.dataset.theme=document.documentElement.dataset.theme==='dark'?'light':'dark';});$('chooseFile').addEventListener('click',()=>$('fileInput').click());$('fileInput').addEventListener('change',e=>loadFile(e.target.files[0]));for(const name of ['dragover','dragleave','drop'])$('dropzone').addEventListener(name,e=>{e.preventDefault();$('dropzone').classList.toggle('dragging',name==='dragover');if(name==='drop')loadFile(e.dataTransfer.files[0]);});$('sampleCsvBtn').addEventListener('click',()=>download('fictional_broker_sample.csv',sampleCSV(),'text/csv;charset=utf-8'));$('supplierSearch').addEventListener('input',renderSuppliers);$('decisionFilter').addEventListener('change',renderSuppliers);$('memoBtn').addEventListener('click',()=>openText('Supplier scenario memo',memo(),'cbam_scenario_memo.txt'));$('hedgeCsvBtn').addEventListener('click',()=>download(`cbam_scenario_hedge_${state.year}.csv`,['scenario_year,quarter,mass_t,cumulative_model_certificates,model_holding_ratio,model_required,reference_price_eur,model_reserve_eur',...state.lastComputed.hedgeRows.map(r=>[r.year,r.q,r.mass.toFixed(3),r.cumCerts.toFixed(3),r.hedgeRatio,r.req.toFixed(3),r.ets,r.reserveEur.toFixed(2)].join(','))].join('\n'),'text/csv;charset=utf-8'));$('jsonBtn').addEventListener('click',()=>download(`cbam_scenario_${state.year}.json`,JSON.stringify(report(),null,2),'application/json'));$('xmlBtn').addEventListener('click',()=>{const d=state.lastComputed;download(`cbam_scenario_${d.year}.xml`,`<?xml version="1.0" encoding="UTF-8"?>\n<IllustrativeCBAMScenario officialDeclaration="false"><ScenarioYear>${d.year}</ScenarioYear><DefaultExposureEUR>${d.totalDefault.toFixed(2)}</DefaultExposureEUR><EstimatedSavingsEUR>${d.totalGrossSavings.toFixed(2)}</EstimatedSavingsEUR></IllustrativeCBAMScenario>`,'application/xml');});$('playbookBtn').addEventListener('click',()=>openText('Launch playbook · draft','Commercial preview only.\n\n1. Demonstrate the fictional sample to customs brokers.\n2. Ask for anonymised input data and permission before evaluating it.\n3. Explain model assumptions, missing CN coverage and independent validation requirements.\n4. Validate the CLI outputs and licensing/payment backend before offering paid filing services.\n\nProposed prices: €149/month per importer; €499/month broker plan. Neither plan is purchasable in this build.','cbam_launch_playbook.txt'));$('closeDialog').addEventListener('click',()=>$('textDialog').close());$('downloadText').addEventListener('click',()=>download(dialogFile,$('dialogContent').textContent));$('copyText').addEventListener('click',async()=>{try{await navigator.clipboard.writeText($('dialogContent').textContent);notify('Copied.');}catch{notify('Clipboard unavailable; use Download text.',true);}});document.querySelectorAll('.nav-link').forEach(a=>a.addEventListener('click',()=>{document.querySelectorAll('.nav-link').forEach(x=>x.classList.remove('active'));a.classList.add('active');}));sample();$('toast').hidden=true;
