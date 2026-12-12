import { useEffect, useRef, useState } from "react";

type Nutrient = "protein_g" | "fat_g" | "cho_g" | "fiber_g";
type NutrientValues = Partial<Record<`${Nutrient}_${"min" | "max"}`, number | null>>;
type Dish = NutrientValues & {
  id: string;
  name: string;
  canteen?: string;
  floor?: string;
  role?: string;
  supply_label?: string;
  price_min?: number;
  price_max?: number;
  kcal_min?: number;
  kcal_max?: number;
  nutrition_source?: string;
  warning?: string;
};

type Plan = {
  ok: boolean;
  id?: number;
  meal?: string;
  canteen?: string;
  floor?: string;
  reason?: string;
  note?: string;
  message?: string;
  alternate_canteen?: string | null;
  items: Dish[];
  reason_pending?: boolean;
  has_order?: boolean;
};

type PlanList = { plans: Plan[]; current_id: number | null; cleared: boolean };

function emptyMeal(meal: string): Plan {
  return { ok: false, meal, items: [], message: "暂无安排，点「换一份」可重新生成。" };
}

type Profile = {
  training_days?: string;
  goal?: string;
  sex?: string;
  age?: number | null;
  height_cm?: number | null;
  weight_kg?: number | null;
  activity?: string;
  want_numbers?: number;
  budget_breakfast?: number | null;
  budget_lunch?: number | null;
  budget_dinner?: number | null;
  preferred_canteen?: string;
  canteen_breakfast?: string;
  canteen_lunch?: string;
  canteen_dinner?: string;
  avoid_text?: string;
  allergens_text?: string;
};

type Macro = "protein_g" | "fat_g" | "cho_g";
type Week = { start: string; end: string; days: number; veg: number; foods: number; proteins: string[] };
type LogItem = NutrientValues & { basis?: string; kcal_min?: number | null; kcal_max?: number | null; canteen?: string; dish_id?: string; name: string; portion: number; role?: string; free_text?: string };
type MealLog = { memo?: string; outside?: boolean; photo_path?: string; items: LogItem[] };
type Canteen = { breakfast: boolean; name: string; dish_count: number; blurb?: string };
type FloorInfo = { floor: string; dish_count: number; hours: string; open: boolean };

const meals = [
  ["breakfast", "早餐"],
  ["lunch", "午餐"],
  ["dinner", "晚餐"],
] as const;

const roleOrder = ["主食", "蛋白质", "蔬菜"];

async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : "请求失败");
  }
  return response.json();
}

function mealLabel(key: string) {
  return meals.find((item) => item[0] === key)?.[1] || key;
}

function portionLabel(portion: number) {
  if (portion === 0.5) return "一半";
  if (portion === 0.25) return "四分之一份";
  return "整份";
}

function shortSupply(label?: string) {
  if (!label) return "";
  if (label.includes("窗口")) return "窗口常备";
  return "食堂菜谱";
}

function estimatePreview(text: string) {
  const match = /^(.*?) \[(估算|标签) ([\d. ]+)\]$/.exec(text);
  if (!match) return text;
  const values = match[3].split(" ");
  const range = (i: number) => match[2] === "标签" ? values[i] : values.slice(i*2, i*2+2).join("–");
  return `${match[1]} · ${match[2]}：${range(0)} 千卡，蛋白质 ${range(1)} 克，脂肪 ${range(2)} 克，碳水 ${range(3)} 克`;
}

function sourceLabel(source?: string) {
  return source === "rough" ? "粗估" : "成分表";
}

function roundRange(min?: number, max?: number, unit = "") {
  if (min == null || max == null) return "";
  if (Math.round(min) === Math.round(max)) return `${Math.round(min)}${unit}`;
  return `${Math.round(min)}–${Math.round(max)}${unit}`;
}

function sortDishes(items: Dish[]) {
  return [...items].sort((a, b) => roleOrder.indexOf(a.role || "") - roleOrder.indexOf(b.role || ""));
}

const nutrientLabels = [["protein_g","蛋白质"],["fat_g","脂肪"],["cho_g","碳水"],["fiber_g","膳食纤维"]] as const;
function nutrientText(item:NutrientValues, key:Nutrient, portion=1) {
  const low=item[`${key}_min`], high=item[`${key}_max`];
  if(low == null || high == null) return "暂无估算";
  const a=Number((low*portion).toFixed(1)), b=Number((high*portion).toFixed(1));
  return a===b ? `${a} 克` : `${a}–${b} 克`;
}
function NutrientFacts({item,portion=1}: {item:NutrientValues;portion?:number}) {
  return <div className="nutrient-facts" aria-label="营养参考值">{nutrientLabels.map(([key,label])=><div key={key}><small>{label}</small><strong>{nutrientText(item,key,portion)}</strong></div>)}</div>;
}
function NutrientTotals({items}: {items:(NutrientValues & {portion?:number})[]}) {
  const totals:NutrientValues={};
  const gaps:string[]=[];
  for(const [key,label] of nutrientLabels){
    const known=items.filter(i=>i[`${key}_min`]!=null && i[`${key}_max`]!=null);
    if(known.length){
      totals[`${key}_min`]=known.reduce((sum,i)=>sum+i[`${key}_min`]!*(i.portion??1),0);
      totals[`${key}_max`]=known.reduce((sum,i)=>sum+i[`${key}_max`]!*(i.portion??1),0);
    }
    if(known.length<items.length) gaps.push(`${label}${items.length-known.length}项缺失`);
  }
  return <><NutrientFacts item={totals}/>{gaps.length>0 && <small className="muted nutrient-gaps">仅加总已知部分：{gaps.join("，")}，缺失值不按0计。</small>}</>;
}

function MealIllustration({items}: {items:Dish[]}) {
  const names=items.map(i=>i.name);
  const riceMeal=names.length===3 && ["米饭","宫保鸡丁","蒜蓉西兰花"].every(name=>names.includes(name));
  const noodleMeal=names.length===1 && names[0]==="油泼面";
  const src=riceMeal ? "/showcase-lunch.png" : noodleMeal ? "/showcase-dinner.png" : "";
  if(!src) return null;
  return <figure className="meal-illustration">
    <img src={src} alt={riceMeal ? "AI生成搭配示意：米饭、宫保鸡丁和蒜蓉西兰花" : "AI生成菜品示意：油泼面"} loading="lazy" />
    <figcaption>AI 生成的搭配示意图，实际份量与窗口出品可能不同</figcaption>
  </figure>;
}

function macroBreakdown(items: LogItem[]) {
  const definitions = [
    {key:"protein_g",label:"蛋白质",factor:4,color:"#71388D"},
    {key:"fat_g",label:"脂肪",factor:9,color:"#B77FC3"},
    {key:"cho_g",label:"碳水",factor:4,color:"#D9B363"},
  ] as const;
  const known = items.filter(i => definitions.every(d => {
    const low=i[`${d.key}_min`], high=i[`${d.key}_max`];
    return low != null && high != null && Number.isFinite(low) && Number.isFinite(high) && i.portion > 0;
  }));
  const segments = definitions.map(d => {
    const grams=known.reduce((sum,i) => sum+((i[`${d.key}_min`]!+i[`${d.key}_max`]!)/2)*i.portion,0);
    return {...d,grams,energy:grams*d.factor};
  });
  const total=segments.reduce((sum,d)=>sum+d.energy,0);
  return {segments:segments.map(d=>({...d,share:total ? d.energy/total : 0})),total,missing:items.filter(i=>i.portion>0).length-known.length};
}

function MacroChart({items}: {items:LogItem[]}) {
  const data=macroBreakdown(items);
  if (!data.total) return <p className="muted">记录含完整营养数据的食物后，显示三大营养素供能比例。</p>;
  let angle=0;
  const gradient=data.segments.map(d=>{const start=angle;angle+=d.share*360;return `${d.color} ${start}deg ${angle}deg`;}).join(",");
  return <div className="macro-section">
    <h3>三大营养素供能比例</h3>
    <div className="macro-layout">
      <div className="macro-donut" role="img" aria-label={data.segments.map(d=>`${d.label}${Math.round(d.share*100)}%`).join("，")} style={{background:`conic-gradient(${gradient})`}}><span>供能占比</span></div>
      <div className="macro-legend">{data.segments.map(d=><div key={d.key}><i style={{background:d.color}} /><strong>{d.label}</strong><span>{Math.round(d.share*100)}%</span><small>约 {Math.round(d.grams)} 克</small></div>)}</div>
    </div>
    <p className="muted">按已记录份量和估算区间中值计算，蛋白质与碳水每克4千卡、脂肪每克9千卡。{data.missing>0 ? `${data.missing}项营养数据不完整，未计入图表。` : "仅代表已记录食物。"}</p>
  </div>;
}

export function App() {
  const [me, setMe] = useState<{ display_name: string } | null>(null);
  const [profile, setProfile] = useState<Profile>({});
  const [view, setView] = useState<"login" | "profile" | "today" | "records" | "menu">("login");
  const [saving, setSaving] = useState(false);
  const requestVersion = useRef(0);
  const [summaries, setSummaries] = useState<Record<string, { canteen: string; names: string[] }>>({});
  const [meal, setMeal] = useState<(typeof meals)[number][0]>("breakfast");
  const [recordedMeals, setRecordedMeals] = useState<string[]>([]);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [explaining, setExplaining] = useState(false);
  const [plans, setPlans] = useState<Plan[]>([]);
  const [orderText, setOrderText] = useState("");
  const [interpretWithModel, setInterpretWithModel] = useState(true);
  const [changingPlan, setChangingPlan] = useState(false);
  const [labelValues, setLabelValues] = useState(["", "", "", ""]);
  const [outside, setOutside] = useState(false);
  const [memo, setMemo] = useState("");
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const [dris, setDris] = useState<{ show?: boolean; population?: string; rows?: { nutrient: string; metric: string; value: string; unit: string }[]; training?: { protein_g_min: number; protein_g_max: number; label: string } } | null>(null);
  const [canteens, setCanteens] = useState<Canteen[]>([]);
  const [openCanteen, setOpenCanteen] = useState("");
  const [floors, setFloors] = useState<FloorInfo[]>([]);
  const [floor, setFloor] = useState("");
  const [dishes, setDishes] = useState<Dish[]>([]);
  const [query, setQuery] = useState("");
  const [logging, setLogging] = useState(false);
  const [favorites, setFavorites] = useState<string[]>([]);
  const [changingFavorite, setChangingFavorite] = useState(false);
  const [picked, setPicked] = useState<LogItem[]>([]);
  const [replacing, setReplacing] = useState<number | null>(null);
  const [swapQuery, setSwapQuery] = useState("");
  const [swapHits, setSwapHits] = useState<Dish[]>([]);
  const [extra, setExtra] = useState("");
  const [extras, setExtras] = useState<string[]>([]);
  const [photoPath, setPhotoPath] = useState("");
  const [photoFile, setPhotoFile] = useState<File | null>(null);
  const [candidates, setCandidates] = useState<LogItem[] | null>(null);
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");

  async function refresh() {
    const data = await api<{ user: { display_name: string }; profile: Profile }>("/api/me");
    setFavorites(await api<string[]>("/api/favorites"));
    setMe(data.user);
    setProfile({...data.profile, activity: data.profile?.activity || "中等"});
    const logged = await api<{ meals: Record<string, MealLog>; plans: typeof summaries }>("/api/logs");
    setSummaries(logged.plans);
    setRecordedMeals(Object.entries(logged.meals).filter(([, log]) => log.items.length > 0).map(([key]) => key));
    setDris(await api("/api/dris"));
    const list = await api<{ canteens: Canteen[] }>("/api/canteens");
    setCanteens(list.canteens);
    setView(data.profile?.goal ? "today" : "profile");
  }

  useEffect(() => {
    api("/api/me").then(refresh).catch(() => setView("login"));
  }, []);

  async function openMeal(nextMeal: (typeof meals)[number][0]) {
    const version = ++requestVersion.current;
    setPlan(null);
    setPlans([]);
    setMeal(nextMeal);
    setLogging(false);
    setError("");
    const data = await api<PlanList>(`/api/plans?meal=${nextMeal}`);
    if (version !== requestVersion.current) return;
    const current = data.plans.find((item) => item.id === data.current_id) || data.plans[0];
    if (!current && data.cleared) { setPlan(emptyMeal(nextMeal)); return; }
    const next = current || await api<Plan>("/api/plans/generate", { method: "POST", body: JSON.stringify({ meal: nextMeal, defer_reason: true }) });
    if (version !== requestVersion.current) return;
    setPlan(next);
    setPlans(current ? data.plans : next.id ? [next] : []);

  }

  async function replaceMeal(path: string, payload: object) {
    const version = requestVersion.current;
    setChangingPlan(true);
    setError("");
    try {
      const next = await api<Plan>(path, { method: "POST", body: JSON.stringify({meal, ...payload}) });
      if (version !== requestVersion.current) return;
      if (!next.ok) {
        setError(next.message || "暂无符合条件的搭配");
        return;
      }
      setPlan(next);
      setPlans(current => [next, ...current]);
      setSummaries(current => ({...current, [meal]: {canteen: next.canteen || "", names: next.items.map(item => item.name)}}));
    } catch (err) {
      if (version === requestVersion.current) setError(err instanceof Error ? err.message : "暂时无法更换搭配");
    } finally {
      setChangingPlan(false);
    }
  }

  useEffect(() => {
    if (view === "today" && me) openMeal(meal).catch((err) => setError(err.message));
  }, [view, me]);

  async function deletePlan(id: number) {
    const version = ++requestVersion.current;
    setDeleting(true);
    setError("");
    try {
      const data = await api<PlanList>(`/api/plans/${id}`, { method: "DELETE" });
      if (version !== requestVersion.current) return;
      setPlans(data.plans);
      const next = data.plans.find((item) => item.id === data.current_id) || data.plans[0];
      setPlan(next || emptyMeal(meal));
      if (!next) setSummaries((previous) => {
        const updated = { ...previous };
        delete updated[meal];
        return updated;
      });
    } catch (err) { if (version === requestVersion.current) setError(err instanceof Error ? err.message : "删除失败"); }
    finally { setDeleting(false); }
  }

  async function login(path: string, displayName = name, pass = password) {
    setError("");
    try {
      await api(path, { method: "POST", body: JSON.stringify({ display_name: displayName, password: pass }) });
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "登录失败");
    }
  }

  useEffect(() => {
    if (plan?.meal && plan.canteen) {
      const key = plan.meal;
      const summary = { canteen: plan.canteen, names: plan.items.map((item) => item.name) };
      setSummaries((current) => ({ ...current, [key]: summary }));
    }
  }, [plan]);

  async function saveProfile() {
    setSaving(true);
    setError("");
    try {
      await api("/api/profile", { method: "PUT", body: JSON.stringify({ ...profile, goal: profile.goal || "均衡", want_numbers: profile.want_numbers ? 1 : 0 }) });
      setPlan(null);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  function favoriteButton(item: LogItem) {
    const id = item.dish_id;
    if (!id) return null;
    const liked = favorites.includes(id);
    return <button className={liked ? "chip on" : "chip"} aria-pressed={liked} aria-label={item.name + " · 还想再吃"}
      disabled={changingFavorite} onClick={async () => {
        setChangingFavorite(true);
        try {
          await api("/api/favorites/" + encodeURIComponent(id), { method: "PUT", body: JSON.stringify({ favorite: !liked }) });
          setFavorites((current) => liked ? current.filter((key) => key !== id) : [...current, id]);
        } catch (err) { setError(err instanceof Error ? err.message : "收藏失败"); }
        finally { setChangingFavorite(false); }
      }}>{liked ? "♥" : "♡"} 还想再吃</button>;
  }

  async function pickFavorite() {
    const version = ++requestVersion.current;
    setError("");
    try {
      const next = await api<Plan>("/api/plans/generate", { method: "POST", body: JSON.stringify({ meal, favorites_only: true }) });
      if (version !== requestVersion.current) return;
      if (!next.ok) { setError(next.message || "暂无合适的收藏搭配"); return; }
      setPlan(next);
      setPlans((current) => [next, ...current]);
    } catch (err) { if (version === requestVersion.current) setError(err instanceof Error ? err.message : "推荐失败"); }
  }

  function startLog(away: boolean) {
    setLabelValues(["", "", "", ""]);
    setOutside(away);
    setMemo("");
    setError("");
    setPicked((away ? [] : plan?.items || []).map((item) => ({ dish_id: item.id, name: item.name, portion: 1, role: item.role })));
    setExtras([]);
    setExtra("");
    setPhotoPath("");
    setPhotoFile(null);
    setCandidates(null);
    setReplacing(null);
    setLogging(true);
  }

  async function searchSwap(text: string) {
    setSwapQuery(text);
    if (!text.trim()) {
      setSwapHits([]);
      return;
    }
    const canteen = plan?.canteen || profile.preferred_canteen || "";
    const data = await api<{ dishes: Dish[] }>(`/api/dishes?canteen=${encodeURIComponent(canteen)}&q=${encodeURIComponent(text)}`);
    setSwapHits(data.dishes.slice(0, 8));
  }

  async function saveLog() {
    if (saving || uploading) return;
    const items = [
      ...picked.filter((item) => item.dish_id || item.free_text?.trim()),
      ...[...extras, extra.trim()].filter(Boolean).map((text) => ({ free_text: text, portion: 1, is_extra: !outside })),
    ];
    if (!items.length) {
      setError("请先写下吃了什么。");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const result = await api<{ dinner?: Plan }>("/api/logs", {
        method: "POST", body: JSON.stringify({ meal, items, photo_path: photoPath, memo, outside }),
      });
      const dinner = result.dinner;
      if (dinner?.canteen) {
        const summary = { canteen: dinner.canteen, names: dinner.items.map((dish) => dish.name) };
        setSummaries((current) => ({ ...current, dinner: summary }));
      }
      setLogging(false);
      setRecordedMeals(current => [...new Set([...current, meal])]);
      setView("records");
    } catch (err) {
      setError(err instanceof Error ? err.message : "记录保存失败");
    } finally {
      setSaving(false);
    }
  }

  if (view === "login") {
    return (
      <main className="app login-page">
        <header className="login-cover">
          <div className="cover-title"><p className="eyebrow">清华园 · 食堂饮食助手</p><h1>饭有谱</h1></div>
          <img src="/lunch-study.jpg" alt="水彩插画：木托盘上的米饭、番茄炒蛋和青菜" />
        </header>
        <div className="card">
          <h2>登录食堂助手</h2>
          <label className="field">显示名<input value={name} onChange={(event) => setName(event.target.value)} /></label>
          <label className="field">密码<input type="password" value={password} onChange={(event) => setPassword(event.target.value)} /></label>
          {error && <p className="error">{error}</p>}
          <button className="btn block" onClick={() => login("/api/login")}>进入</button>
          <button className="btn secondary block" onClick={() => login("/api/register")}>注册</button>
          <button className="text-btn" onClick={() => login("/api/login", "清华体验官（演示）", "demo2026")}>使用完整演示账号</button>
          <p className="muted demo-login-hint">已备好个人档案、两周饮食记录与餐食图片，全部为演示数据</p>
        </div>
      </main>
    );
  }

  return (
    <main className={`app page-${view}${logging ? " is-logging" : ""}`}>
      <header className="top">
        <div>
          <p className="eyebrow">饭有谱 · 清华园</p>
          <h1>{view === "today" ? (logging ? "记下这一餐" : "今日三餐") : view === "menu" ? "食堂菜单" : view === "records" ? "我的食堂记录" : "饮食档案"}</h1>
        </div>
        <div className="avatar">{me?.display_name?.slice(0, 1)}</div>
      </header>
      {error && <p className="error">{error}</p>}

      {view === "today" && !logging && (
        <>
          <section className="day-progress" aria-label="今日记录进度">
            <div><strong>今天的饮食日程</strong><span>已记录 {recordedMeals.length} / 3 餐</span></div>
            <progress value={recordedMeals.length} max={3} />
            <small>先选餐，吃完按实际份量记下来</small>
          </section>
          <section className="meal-list">
            {meals.map(([key, label]) => {
              const summary = summaries[key];
              const canteen = summary?.canteen || profile[`canteen_${key}`] || profile.preferred_canteen || "紫荆园";
              const active = meal === key;
              return (
                <button key={key} className={active ? "meal-row active" : "meal-row"} onClick={() => openMeal(key).catch((err) => setError(err.message))}>
                  <span>{label}{recordedMeals.includes(key) && <small className="logged-mark">已记录</small>}</span>
                  <span className="muted">{canteen} · {summary?.names.length ? summary.names.join("、") : "暂无安排"}</span>
                </button>
              );
            })}
          </section>
          <form className="card" onSubmit={async event => {
            event.preventDefault();
            if (changingPlan || !orderText.trim()) return;
            const version = ++requestVersion.current;
            setChangingPlan(true);
            setError("");
            try {
              const next = await api<Plan>("/api/plans/generate", {
                method: "POST", body: JSON.stringify({meal, query: orderText, interpret_with_model: interpretWithModel}),
              });
              if (version !== requestVersion.current) return;
              if (!next.ok) { setError(next.message || "暂无符合条件的搭配"); return; }
              const target = meals.find(([key]) => key === next.meal)?.[0] || meal;
              await openMeal(target);
              setSummaries(s => ({ ...s, [target]: {canteen: next.canteen || "", names: next.items.map(i => i.name)} }));
            } catch (err) {
              if (version === requestVersion.current) setError(err instanceof Error ? err.message : "点餐失败");
            } finally {
              setChangingPlan(false);
            }
          }}>
            <label className="field">一句话点餐<input value={orderText} onChange={e => setOrderText(e.target.value)} placeholder={({"breakfast": "早餐想吃鸡蛋，预算10元", "lunch": "午餐25元以内，紫荆园二楼，想吃鸡肉", "dinner": "晚餐想吃面，预算20元"} as Record<string, string>)[meal]} maxLength={300} /></label>
            <label className="order-model"><input type="checkbox" checked={interpretWithModel} onChange={e => setInterpretWithModel(e.target.checked)} /> 提交时发送这句话给AI 模型理解</label>
            <div className="row">
              <button className="btn small" disabled={!orderText.trim() || changingPlan}>{changingPlan ? "正在搭配…" : "按这句话搭配"}</button>
              {({"breakfast": ["早餐想吃鸡蛋，预算10元", "早餐想喝豆浆，预算8元"], "lunch": ["午餐想吃川菜，预算30元", "午餐25元以内，要一份盖饭"], "dinner": ["晚餐想吃面，预算20元", "晚餐清淡一点，多些蔬菜，预算20元"]} as Record<string, string[]>)[meal].map(example => (
                <button type="button" key={example} className="chip" disabled={changingPlan} onClick={() => setOrderText(example)}>{example}</button>
              ))}
            </div>
          </form>
          <section className="card hero">
            <div className="card-kicker">{mealLabel(meal)} · {plan?.canteen} {plan?.floor}</div>
            {!!plan?.items.length && <MealIllustration items={plan.items} />}
            {!!plan?.items.length && plan.items.every(item => item.price_max != null) && (
              <p className="muted">整餐参考价 {plan.items.reduce((sum, item) => sum + (item.price_max ?? 0), 0)} 元（以窗口售价为准）</p>
            )}
            {!!plan?.items.length && <div className="meal-nutrient-total"><strong>整餐营养参考（按各一份）</strong><NutrientTotals items={plan.items}/><small className="muted">营养为参考估算，膳食纤维仅在参考配方有依据时列出。</small></div>}
            {sortDishes(plan?.items || []).map((item) => (
              <div className="dish" key={item.id}>
                <div className="dish-head">
                  <strong>{item.name}</strong>
                  <span className="tag">{item.role}</span>
                </div>
                <div className="tag-row">
                  <span className="tag quiet">{shortSupply(item.supply_label)}</span>
                  <span className="tag quiet">{sourceLabel(item.nutrition_source)}</span>
                </div>
                <div className="muted">参考价 {item.price_max} 元 · {roundRange(item.kcal_min, item.kcal_max, " 千卡")}</div>
                <NutrientFacts item={item}/>
                {item.warning && <div className="warn">{item.warning}</div>}
                <div className="row">
                  <button className="btn secondary small" disabled={changingPlan} onClick={() => replaceMeal("/api/exclusions", {dish_id: item.id, reason: "sold_out"})}>卖完了</button>
                  <button className="btn secondary small" disabled={changingPlan} onClick={() => replaceMeal("/api/exclusions", {dish_id: item.id, reason: "dislike"})}>不爱吃</button>
                </div>
              </div>
            ))}
            {!plan?.ok && <p>{plan?.message || "正在安排这一餐。"}</p>}
            {plan?.alternate_canteen && <p className="muted">附近还可以去 {plan.alternate_canteen}。</p>}
            {plan?.reason ? <p className="reason">{plan.reason}</p> : plan?.id && (
              <button className="btn secondary small" disabled={explaining} onClick={async () => {
                setExplaining(true);
                try {
                  const result = await api<Plan>(`/api/plans/${plan.id}/explain`, { method: "POST" });
                  setPlan(current => current?.id === result.id ? result : current);
                } catch (err) {
                  setError(err instanceof Error ? err.message : "暂时无法获取推荐理由");
                } finally {
                  setExplaining(false);
                }
              }}>{explaining ? "正在获取理由…" : "为什么推荐这餐？"}</button>
            )}
            {plan?.note && <p className="muted">{plan.note}</p>}
            {!!plans.length && (
              <div className="dots">
                {plans.map((item, index) => (
                  <div key={item.id} className={item.id === plan?.id ? "plan-pill active" : "plan-pill"}>
                    <button disabled={deleting} aria-pressed={item.id === plan?.id} onClick={() => api<Plan>("/api/plans/select", { method: "POST", body: JSON.stringify({ id: item.id }) }).then(setPlan).catch((err) => setError(err.message))}>安排{plans.length - index}</button>
                    <button className="remove-plan" disabled={deleting} aria-label={`删除安排${plans.length - index}`} title={`删除安排${plans.length - index}`} onClick={() => item.id && deletePlan(item.id)}>×</button>
                  </div>
                ))}
              </div>
            )}
            <div className="row">
              <button className="btn" disabled={changingPlan} onClick={() => replaceMeal("/api/plans/generate", {regenerate: true})}>换一份</button>
              {plan?.has_order && <button className="btn secondary" disabled={changingPlan} onClick={() => replaceMeal("/api/plans/generate", {regenerate: true, use_profile: true})}>按档案重新搭配</button>}
              <button className="btn secondary" onClick={pickFavorite}>吃个喜欢的</button>
              <button className="btn secondary" disabled={saving || !plan?.items.length || plan.meal !== meal} onClick={() => startLog(false)}>就吃这个</button>
              <button className="btn secondary" onClick={() => startLog(true)}>不吃食堂</button>
            </div>
          </section>
        </>
      )}

      {view === "today" && logging && (
        <section className="card">
          <h2>记下{mealLabel(meal)}{outside && " · 不吃食堂"}</h2>
          {picked.map((item, index) => (
            <div className="dish" key={`${item.dish_id}${index}`}>
              <div className="dish-head">
                {item.dish_id ? <strong>{item.name}</strong> :
                  <input aria-label="修正识别名称" value={item.name} onChange={event => {
                    const name = event.target.value;
                    setPicked(current => current.map((entry, i) => i === index ? { ...entry, name, free_text: name } : entry));
                  }} />}
                <span className="tag">{item.role || "文字记录"}</span>
              </div>
              <div className="row">
                {favoriteButton(item)}
                <button className="chip" disabled={uploading || saving || !item.name.trim()} onClick={async () => {
                  setUploading(true); setError("");
                  try {
                    const data = await api<{record:string}>("/api/nutrition/estimate",{method:"POST", body:JSON.stringify({text:item.name})});
                    setPicked(old => old.map(entry => entry === item ? {...entry,free_text:data.record} : entry));
                  } catch(err) { setError(err instanceof Error ? err.message : "估算失败"); }
                  finally { setUploading(false); }
                }}>AI 模型估算一份营养</button>
                {item.free_text?.includes("[估算 ") && <small>{estimatePreview(item.free_text)}（按一份，保存时折算）</small>}
                <button className="btn secondary small" onClick={() => setPicked(picked.filter((_, i) => i !== index))}>移除</button>
                {[1, 0.5, 0.25].map((portion) => (
                  <button key={portion} className={item.portion === portion ? "btn small" : "btn secondary small"} onClick={() => setPicked(picked.map((entry, entryIndex) => entryIndex === index ? { ...entry, portion } : entry))}>{portionLabel(portion)}</button>
                ))}
                <button className="btn secondary small" onClick={() => { setReplacing(index); setSwapQuery(""); setSwapHits([]); }}>换一道</button>
              </div>
              {replacing === index && (
                <div>
                  <input placeholder="搜索当前食堂的菜" value={swapQuery} onChange={(event) => searchSwap(event.target.value)} />
                  {swapHits.map((hit) => (
                    <button key={hit.id} className="swap" onClick={() => { setPicked(picked.map((entry, entryIndex) => entryIndex === index ? { dish_id: hit.id, name: hit.name, portion: entry.portion, role: hit.role } : entry)); setReplacing(null); }}>{hit.name}</button>
                  ))}
                </div>
              )}
            </div>
          ))}
          {extras.map((text,i) => <div key={i} className="muted">补记 · {estimatePreview(text)} <button className="chip" onClick={() => setExtras(old=>old.filter((_,j)=>j!==i))}>移除</button></div>)}
          <label className="field">{outside ? "这餐吃了什么" : "再补记一项"}
            <div className="row">
              <input placeholder="豆浆、饮料、加餐" value={extra} onChange={(event) => setExtra(event.target.value)} />
              <button className="btn small" onClick={() => { if (extra.trim()) { setExtras([...extras, extra.trim()]); setExtra(""); } }}>添加</button>
            </div>
          </label>
          <label className="field">随手记<textarea rows={3} value={memo} onChange={(event) => setMemo(event.target.value)} placeholder="今天心情怎么样？这道菜口味如何？" /></label>
          <button className="chip" disabled={!extra.trim() || saving || uploading} onClick={async () => {
            setUploading(true); setError("");
            try {
              const data = await api<{record:string}>("/api/nutrition/estimate",{method:"POST",body:JSON.stringify({text:extra.trim()})});
              setExtras(old=>[...old,data.record]); setExtra("");
            } catch(err) { setError(err instanceof Error ? err.message : "估算失败"); }
            finally { setUploading(false); }
          }}>发送补记描述至AI 模型估算并添加</button>
          <details><summary>按包装标签补记</summary>
            <p className="muted">在上方补记框输入食物名称，下面填写实际吃下这一份对应的标签数值。</p>
            {["热量（千卡）","蛋白质（克）","脂肪（克）","碳水（克）"].map((label,i) =>
              <label className="field" key={label}>{label}<input type="number" min="0" step="any" value={labelValues[i]} onChange={e => setLabelValues(old => old.map((v,j) => i===j ? e.target.value : v))}/></label>)}
            <button className="chip" disabled={!extra.trim() || labelValues.some(v => !v.trim() || !Number.isFinite(+v) || +v<0 || +v>10000)} onClick={() => {
              setExtras(old => [...old, extra.trim()+" [标签 "+labelValues.map(Number).join(" ")+"]"]); setExtra(""); setLabelValues(["","","",""]);
            }}>加入这一项标签记录</button>
          </details>
          <label className="field">餐盘照片
            <input type="file" disabled={uploading || saving} accept="image/*" onChange={async (event) => {
              const file = event.target.files?.[0];
              if (!file) return;
              setPhotoFile(null);
              setCandidates(null);
              setPhotoPath("");
              const body = new FormData();
              body.append("file", file);
              setUploading(true);
              setError("");
              try {
                const response = await fetch("/api/upload", { method: "POST", credentials: "include", body });
                if (!response.ok) throw new Error("照片上传失败，请重新选择。");
                setPhotoPath((await response.json()).path);
                setPhotoFile(file);
              } catch (err) { setError(err instanceof Error ? err.message : "照片上传失败"); }
              finally { setUploading(false); }
            }} />
          </label>
          {uploading && <p>正在处理，请稍候…</p>}
          {photoPath && <img className="meal-photo" src={photoPath} alt="本餐照片预览" />}
          {photoFile && <button className="btn secondary" disabled={uploading || saving} onClick={async () => {
            setUploading(true);
            setError("");
            const body = new FormData();
            body.append("file", photoFile);
            try {
              const url = outside ? "/api/recognize" : "/api/recognize?canteen=" + encodeURIComponent(plan?.canteen || profile.preferred_canteen || "");
              const res = await fetch(url, { method: "POST", body });
              const data = await res.json();
              if (!res.ok) throw new Error(data.detail || "识别失败");
              setCandidates(data.items);
            } catch (err) { setError(err instanceof Error ? err.message : "识别失败"); }
            finally { setUploading(false); }
          }}>发送照片至AI 模型并识别</button>}
          {candidates !== null && <div className="reason" aria-live="polite">
            {candidates.length ? <>
              <p>识别候选：{candidates.map(item => item.name + " " + item.portion + " 份").join("、")}</p>
              <button className="chip" onClick={() => { setPicked(candidates); setCandidates(null); setReplacing(null); }}>替换当前菜品，再核对实际份量</button>
            </> : <p>照片中没有识别出清晰的食物，请手动记录。</p>}
            <button className="chip" onClick={() => setCandidates(null)}>保留原记录</button>
          </div>}
          <div className="row">
            <button className="btn" disabled={saving || uploading} onClick={() => saveLog()}>保存</button>
            <button className="btn secondary" disabled={saving || uploading} onClick={() => setLogging(false)}>返回</button>
          </div>
        </section>
      )}

      {view === "records" && <Records favoriteButton={favoriteButton} />}

      {view === "menu" && (
        <section>
          <label className="field"><input placeholder="搜索菜名" value={query} onChange={(event) => setQuery(event.target.value)} /></label>
          <button className="btn secondary small" onClick={() => api<{ dishes: Dish[] }>(`/api/dishes?q=${encodeURIComponent(query)}`).then((data) => { setDishes(data.dishes); setOpenCanteen(""); })}>搜索</button>
          {!openCanteen && dishes.length === 0 && canteens.map((item) => (
            <button key={item.name} className="meal-row" onClick={async () => {
              setOpenCanteen(item.name);
              setFloor("");
              setDishes([]);
              const data = await api<{ floors: FloorInfo[] }>(`/api/canteens/${encodeURIComponent(item.name)}?meal=${meal}`);
              setFloors(data.floors);
            }}>
              <span>{item.name}</span>
              <span className="muted">{item.dish_count} 道菜</span>
            </button>
          ))}
          {openCanteen && !floor && (
            <>
              <button className="text-btn" onClick={() => setOpenCanteen("")}>返回食堂</button>
              <h2>{openCanteen}</h2>
              {floors.map((item) => (
                <button key={item.floor} className="meal-row" onClick={async () => {
                  setFloor(item.floor);
                  const data = await api<{ dishes: Dish[] }>(`/api/dishes?canteen=${encodeURIComponent(openCanteen)}&floor=${encodeURIComponent(item.floor)}`);
                  setDishes(data.dishes);
                }}>
                  <span>{item.floor}</span>
                  <span className="muted">{item.hours} · {item.dish_count} 道</span>
                </button>
              ))}
            </>
          )}
          {floor && (
            <>
              <button className="text-btn" onClick={() => { setFloor(""); setDishes([]); }}>返回楼层</button>
              <h2>{openCanteen} {floor}</h2>
            </>
          )}
          {dishes.map((item) => (
            <div className="dish" key={item.id}>
              <strong>{item.name}</strong>
              <div className="muted">{item.canteen} {item.floor} · {shortSupply(item.supply_label)} · {sourceLabel(item.nutrition_source)} {roundRange(item.kcal_min, item.kcal_max, " 千卡")}</div>
            </div>
          ))}
        </section>
      )}

      {view === "profile" && (
        <div>
          <section className="card">
            <h2>认识一下你</h2>
            <p className="muted">完善档案后，可查看对应人群的参考摄入量。以下信息均可选填。</p>
            <div className="profile-grid">
              <label className="field">生理性别<select value={profile.sex || ""} onChange={e => setProfile({...profile,sex:e.target.value})}>
                <option value="">暂不填写</option><option>女</option><option>男</option>
              </select></label>
              <label className="field">年龄（岁）<input type="number" min="1" max="120" value={profile.age ?? ""} placeholder="例如 23" onChange={e => setProfile({...profile,age:e.target.value === "" ? null : Number(e.target.value)})} /></label>
              <label className="field">身高（厘米）<input type="number" min="50" max="250" step="0.1" value={profile.height_cm ?? ""} placeholder="例如 165" onChange={e => setProfile({...profile,height_cm:e.target.value === "" ? null : Number(e.target.value)})} /></label>
              <label className="field">体重（公斤）<input type="number" min="10" max="400" step="0.1" value={profile.weight_kg ?? ""} placeholder="例如 55" onChange={e => setProfile({...profile,weight_kg:e.target.value === "" ? null : Number(e.target.value)})} /></label>
            </div>
            <label className="field">日常活动量<select value={profile.activity || "中等"} onChange={e => setProfile({...profile,activity:e.target.value})}>
              <option value="轻">较少活动，以久坐为主</option><option value="中等">中等活动，有日常走动</option><option value="重">较多活动，体力活动较多</option>
            </select></label>
          </section>
          <section className="card">
              <h2>这一阵想怎么吃</h2>
              <div className="chips">
                {["均衡", "维持", "减脂", "增肌"].map((goal) => (
                  <button key={goal} className={(profile.goal || "均衡") === goal ? "chip on" : "chip"} onClick={() => setProfile({ ...profile, goal })}>{goal}</button>
                ))}
              </div>
          </section>
          <section className="card">
              <h2>每周训练安排</h2>
              <div className="chips">{["一","二","三","四","五","六","日"].map((d,i) => {
                const days = (profile.training_days || "").split(",").filter(Boolean);
                const selected = days.includes(String(i));
                return <button key={d} aria-pressed={selected} className={selected?"chip on":"chip"} onClick={() => setProfile({...profile,training_days:(selected?days.filter(v=>v!==String(i)):[...days,String(i)]).sort().join(",")})}>周{d}</button>;
              })}</div>
              <h2>三餐餐厅与预算</h2>
              {meals.map(([key, label]) => (
                <div key={key} className="meal-settings"><label className="field">{label}餐厅
                  <select value={profile[`canteen_${key}`] || profile.preferred_canteen || "紫荆园"}
                    onChange={(event) => setProfile({ ...profile, [`canteen_${key}`]: event.target.value })}>
                    {canteens.filter((item) => key !== "breakfast" || item.breakfast).map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}
                  </select>
                </label>
                <div className="field"><label htmlFor={`budget-${key}`}>{label}预算（元）</label>
                  <div className="budget-stepper">
                    <button className="chip" aria-label={label + "预算减少1元"} disabled={(profile[`budget_${key}`] ?? 0) <= 0}
                      onClick={() => setProfile({ ...profile, [`budget_${key}`]: Math.max(0, (profile[`budget_${key}`] ?? 0) - 1) })}>−</button>
                    <input id={`budget-${key}`} type="number" min="0" step="1" placeholder="不限" value={profile[`budget_${key}`] ?? ""}
                      onChange={(event) => setProfile({ ...profile, [`budget_${key}`]: event.target.value === "" ? null : Number(event.target.value) })} />
                    <button className="chip" aria-label={label + "预算增加1元"}
                      onClick={() => setProfile({ ...profile, [`budget_${key}`]: (profile[`budget_${key}`] ?? 0) + 1 })}>＋</button>
                  </div>
                </div>
                <button className={profile[`budget_${key}`] == null ? "chip on" : "chip"} aria-label={label + "预算不限"}
                  aria-pressed={profile[`budget_${key}`] == null} onClick={() => setProfile({ ...profile, [`budget_${key}`]: null })}>不限</button>
                </div>
              ))}
          </section>
          <section className="card">
              <h2>有什么不能吃</h2>
              <label className="field">忌口<input value={profile.avoid_text || ""} onChange={(event) => setProfile({ ...profile, avoid_text: event.target.value })} placeholder="香菜、辣" /></label>
              <label className="field">过敏原<input value={profile.allergens_text || ""} onChange={(event) => setProfile({ ...profile, allergens_text: event.target.value })} placeholder="花生、虾" /></label>
          </section>
          <section className="card">
              <h2>要不要看参考摄入量</h2>
              <p className="muted">按已填写的性别、年龄和活动量选择参考数据。当前覆盖18–49岁成人；身高保存在档案中，体重用于增肌蛋白质参考。</p>
              <button className={profile.want_numbers ? "chip on" : "chip"} onClick={() => setProfile({ ...profile, want_numbers: profile.want_numbers ? 0 : 1 })}>{profile.want_numbers ? "显示参考" : "先不看数字"}</button>
              {dris?.show && (
                <div className="reference">
                  <div>{dris.population} · {profile.activity || "中等"}活动</div>
                  {(dris.rows || []).map((row) => <div key={row.nutrient + row.metric}>{row.nutrient === "能量" ? "能量" : "蛋白质"} {row.value} {row.unit}</div>)}
                  {dris.training && <div className="muted">增肌蛋白质约 {dris.training.protein_g_min}–{dris.training.protein_g_max} 克。{dris.training.label}</div>}
                </div>
              )}
          </section>
          <button className="btn block" disabled={saving} onClick={saveProfile}>{saving ? "正在更新三餐…" : "保存并更新三餐"}</button>
          <div className="account-actions">
            <button className="text-btn" onClick={() => api("/api/reset-today", { method: "POST" }).then(() => refresh())}>重置今日推荐</button>
            <button className="text-btn" onClick={() => api("/api/logout", { method: "POST" }).then(() => setView("login"))}>退出</button>
          </div>
        </div>
      )}

      {!logging && (
        <nav className="nav" aria-label="主要页面">
          <button className={view === "today" ? "active" : ""} onClick={() => { if (view === "today") openMeal("breakfast").catch(err => setError(err.message)); else { setMeal("breakfast"); setView("today"); } }}>今天</button>
          <button className={view === "records" ? "active" : ""} onClick={() => { ++requestVersion.current; setError(""); setView("records"); }}>记录</button>
          <button className={view === "menu" ? "active" : ""} onClick={() => { setView("menu"); setOpenCanteen(""); setFloor(""); setDishes([]); }}>菜单</button>
          <button className={view === "profile" ? "active" : ""} onClick={() => { ++requestVersion.current; setView("profile"); }}>我的</button>
        </nav>
      )}
    </main>
  );
}
function energy(items: LogItem[]) {
  let min = 0, max = 0, known = 0;
  for (const item of items) {
    if (item.kcal_min == null || item.kcal_max == null) continue;
    min += item.kcal_min * item.portion;
    max += item.kcal_max * item.portion;
    known++;
  }
  return {
    text: known ? roundRange(min, max, " 千卡") : "暂无热量估算",
    missing: items.length - known,
  };
}

function Records({ favoriteButton }: { favoriteButton: (item: LogItem) => React.ReactNode }) {
  const [weeks,setWeeks] = useState<Week[]>([]);
  const [dates, setDates] = useState<string[]>([]);
  const [date, setDate] = useState("");
  const [records, setRecords] = useState<Record<string, MealLog> | null>(null);
  const [exportOpen, setExportOpen] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    api<{ today: string; dates: string[] }>("/api/logs/dates").then((data) => {
      if (active) {
        setDates([...new Set([data.today, ...data.dates])]);
        setDate(data.today);
      }
    }).catch((err) => { if (active) setError(err.message); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!date) return;
    let active = true;
    setWeeks([]);
    api<Week[]>(`/api/review?day=${date}`).then(data => { if(active) setWeeks(data); }).catch(err => { if(active) setError(err.message); });
    setError("");
    api<{ meals: Record<string, MealLog> }>(`/api/logs?day=${date}`).then((data) => {
      if (active) setRecords(data.meals);
    }).catch((err) => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [date]);

  const allItems = Object.values(records || {}).flatMap((record) => record.items);
  const total = energy(allItems);
  return <>
    <section className="card">
      <label className="field">记录日期
        <select value={date} onChange={(event) => { setRecords(null); setDate(event.target.value); }}>
          {dates.map((day) => <option key={day}>{day}</option>)}
        </select>
      </label>
      {records && <>
        <div className="muted">当日已记录热量（估算）</div>
        <strong className="energy-total">{allItems.length ? total.text : "尚无用餐记录"}</strong>
        {total.missing > 0 && <div className="muted">{total.missing} 项缺少热量数据，未计入合计。</div>}
        <NutrientTotals items={allItems}/>
        <MacroChart items={allItems} />
      </>}
      {date && <button className="btn small" onClick={() => setExportOpen(true)}>导出</button>}
      {exportOpen && <ImageExport date={date} dates={dates} close={() => setExportOpen(false)} />}
    </section>
    {!!weeks.length && <section className="card"><h2>两周饮食回顾</h2>
      {weeks.map(w => <p key={w.end}><strong>{w.start} 至 {w.end}</strong><br/>{w.days ? `已记录 ${w.days} 天，出现蔬菜类的有 ${w.veg} 天，共 ${w.foods} 种记录名称。已辨认的蛋白质来源：${w.proteins.join("、") || "暂无"}。` : "这七天没有记录。"}</p>)}
      {weeks.length === 2 && weeks.every(w=>w.days>0) && <p>在有记录的日子中，出现蔬菜类的比例从前七天的 {Math.round(100*weeks[1].veg/weeks[1].days)}% 变为最近七天的 {Math.round(100*weeks[0].veg/weeks[0].days)}%。</p>}
      <div className="muted">按所选日期向前比较两个连续七天。缺记日、未辨认的食材均不推断。</div>
    </section>}
    {error ? <p className="error">{error}</p> : !records && <p className="muted">正在读取记录…</p>}
    {records && meals.map(([key, label]) => {
      const items = records[key]?.items || [];
      const locations = [...new Set(items.map((item) => item.canteen).filter(Boolean))];
      return <section className="card" key={key}>
        <div className="dish-head"><h2>{label}</h2>{!!items.length && <span className="tag">{energy(items).text}</span>}</div>
        {records[key]?.outside && <p className="muted">不吃食堂</p>}
        {!!locations.length && <p className="muted">{locations.join("、")}</p>}
        {!!items.length && <div className="meal-nutrient-total"><strong>本餐已记录营养</strong><NutrientTotals items={items}/></div>}
        {items.length ? items.map((item, index) => (
          <div className="dish record-dish" key={index}>
            <div className="dish-head">
            <span>{item.name} <small className="muted">{item.portion} 份</small></span>
            <span className="muted">{energy([item]).text}</span>
            {favoriteButton(item)}
            </div>
            <NutrientFacts item={item} portion={item.portion}/>
            <small className="muted">按已食用的 {item.portion} 份折算。{item.basis}</small>
          </div>
        )) : <p className="muted">尚未记录</p>}
        {records[key]?.memo && <p className="meal-memo"><strong>随手记</strong> {records[key].memo}</p>}
        {records[key]?.photo_path && <img loading="lazy" className="meal-photo" src={records[key].photo_path} alt={label + "照片"} />}
      </section>;
    })}
  </>;
}

type DayRecords = Record<string, MealLog>;

function ImageExport({ date, dates, close }: { date: string; dates: string[]; close: () => void }) {
  const [start, setStart] = useState(new Date(Date.parse(date) - 6 * 86400000).toISOString().slice(0, 10));
  const [end, setEnd] = useState(date);
  const [image, setImage] = useState<Blob | null>(null);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { dialog.current?.showModal(); }, []);
  useEffect(() => {
    if (!image) { setUrl(""); return; }
    const objectUrl = URL.createObjectURL(image);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [image]);

  async function generate() {
    setMessage("");
    setBusy(true);
    try {
      const entries: [string, DayRecords][] = [];
      for (const day of dates.filter((d) => start <= d && d <= end).sort()) {
        const { meals: logs } = await api<{ meals: DayRecords }>(`/api/logs?day=${day}`);
        if (Object.values(logs).some((log) => log.items.length || log.memo || log.photo_path)) entries.push([day, logs]);
      }
      if (!entries.length) throw new Error("所选日期内还没有用餐记录。");
      setImage(await recordImage(start, end, entries));
    } catch (err) { setMessage(err instanceof Error ? err.message : "生成失败，请重试。"); }
    finally { setBusy(false); }
  }

  async function copy() {
    if (!image) return;
    try {
      await navigator.clipboard.write([new ClipboardItem({ "image/png": image })]);
      setMessage("图片已复制，可以粘贴到聊天里。");
    } catch { setMessage("浏览器未允许复制，请长按或右键点击预览图复制，也可以保存图片。"); }
  }

  return <dialog className="image-export" ref={dialog} onCancel={close}>
    <div className="dish-head"><h2>我的食堂记录</h2><button className="chip" onClick={close} aria-label="关闭导出">关闭</button></div>
    <div className="date-range">
      <label className="field">开始日期<input type="date" disabled={busy} value={start} onChange={(e) => { setStart(e.target.value); setImage(null); setMessage(""); }} /></label>
      <label className="field">结束日期<input type="date" disabled={busy} value={end} min={start} onChange={(e) => { setEnd(e.target.value); setImage(null); setMessage(""); }} /></label>
    </div>
    {start > end && <p className="error">结束日期应在开始日期当天或之后。</p>}
    {image && url ? <>
      <div className="row"><button className="btn" onClick={copy}>复制图片</button>
        <a className="btn secondary" href={url} download={`我的食堂记录_${start}_${end}.png`}>保存图片</a></div>
      <p role="status">{message}</p>
      <img className="record-preview" src={url} alt="我的食堂记录长图预览" />
    </> : <>
      <button className="btn" disabled={busy || !start || !end || start > end} onClick={generate}>{busy ? "正在生成…" : "生成长图"}</button>
      {message && <p role="status">{message}</p>}
    </>}
  </dialog>;
}

async function recordImage(start: string, end: string, entries: [string, DayRecords][]): Promise<Blob> {
  const width = 720, margin = 40;
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("当前浏览器无法生成图片。");
  const draw: (() => void)[] = [];
  let y = 38;
  function text(value: string, size: number, color: string, bold = false) {
    const font = (bold ? "bold " : "") + size + 'px "Microsoft YaHei", sans-serif';
    ctx!.font = font;
    const add = (line: string) => {
      const top = y;
      draw.push(() => { ctx!.font = font; ctx!.fillStyle = color; ctx!.fillText(line, margin, top); });
      y += Math.ceil(size * 1.48);
    };
    for (const para of value.split(/\r?\n/)) {
      let line = "";
      for (const char of para) {
        if (line && ctx!.measureText(line + char).width > width - 2 * margin) { add(line); line = ""; }
        line += char;
      }
      add(line);
    }
  }
  text("我的食堂记录", 40, "#660874", true);
  text(start + " 至 " + end, 22, "#766852");
  const macro=macroBreakdown(entries.flatMap(([,logs])=>Object.values(logs).flatMap(log=>log.items)));
  if (macro.total>0) {
    y+=20;
    text("所选日期营养供能占比",25,"#660874",true);
    const top=y;
    draw.push(()=>{
      let angle=-Math.PI/2;
      for (const part of macro.segments) {
        const next=angle+part.share*Math.PI*2;
        ctx.beginPath();ctx.moveTo(140,top+90);ctx.arc(140,top+90,78,angle,next);ctx.closePath();ctx.fillStyle=part.color;ctx.fill();angle=next;
      }
      ctx.beginPath();ctx.arc(140,top+90,43,0,Math.PI*2);ctx.fillStyle="#faf8f3";ctx.fill();
      macro.segments.forEach((part,index)=>{
        ctx.fillStyle=part.color;ctx.fillRect(260,top+15+index*48,15,15);
        ctx.font='21px "Microsoft YaHei",sans-serif';ctx.fillStyle="#38352e";
        ctx.fillText(`${part.label}  ${Math.round(part.share*100)}%   约${Math.round(part.grams)}克`,290,top+10+index*48);
      });
    });
    y+=190;
    text("按记录份量与营养区间中值计算，供能按4 / 9 / 4千卡每克换算",16,"#766852");
    if(macro.missing) text(`${macro.missing}项数据不完整，未计入图表`,16,"#766852");
  }
  for (const [day, logs] of entries) {
    y += 24;
    const ruleY = y;
    draw.push(() => { ctx.fillStyle = "#d8cbd7"; ctx.fillRect(margin, ruleY, width - 2 * margin, 2); });
    y += 18;
    text(day, 30, "#660874", true);
    const total = energy(Object.values(logs).flatMap((log) => log.items));
    text("当日估算 · " + total.text + (total.missing ? `（${total.missing} 项未计入）` : ""), 19, "#766852");
    for (const [key, label] of meals) {
      const log = logs[key];
      if (!log || (!log.items.length && !log.memo && !log.photo_path)) continue;
      y += 12;
      const location = log.outside ? "不吃食堂" : [...new Set(log.items.map((i) => i.canteen).filter(Boolean))].join("、");
      text(label + (location ? " · " + location : ""), 23, "#292722", true);
      text(log.items.map((item) => item.name + (item.portion === 1 ? "" : `（${item.portion} 份）`)).join("、"), 22, "#38352e");
      for(const item of log.items) {
        text(item.name+"："+nutrientLabels.map(([key,label])=>label+" "+nutrientText(item,key,item.portion)).join("，"),17,"#71634f");
      }
      if (log.memo) text("随手记 · " + log.memo, 20, "#71634f");
      if (log.photo_path) {
        const photo = new Image();
        photo.src = log.photo_path;
        await photo.decode().catch(() => { throw new Error(day + label + "的照片读取失败，请重试。"); });
        const scale = Math.min((width - 2 * margin) / photo.width, 320 / photo.height);
        const top = y, height = photo.height * scale;
        draw.push(() => ctx.drawImage(photo, margin, top, photo.width * scale, height));
        y += height + 8;
      }
    }
  }
  const height = Math.ceil(y + 34);
  const scale = Math.min(1.5, 32000 / height, Math.sqrt(16000000 / (width * height)));
  canvas.width = Math.ceil(width * scale);
  canvas.height = Math.ceil(height * scale);
  ctx.scale(scale, scale); ctx.fillStyle = "#faf8f3"; ctx.fillRect(0, 0, width + 1, height + 1);
  ctx.textBaseline = "top";
  draw.forEach((paint) => paint());
  return new Promise((resolve, reject) => canvas.toBlob((blob) => blob ? resolve(blob) : reject(new Error("图片生成失败，请缩短日期范围重试。")), "image/png"));
}
