import { esc } from "../ui.js";
import { featureLabels, featureOrder, featureUnits, formatNumber, paperNames } from "./labels.js";

function axisRows(range) {
  if (!range) return "";
  return featureOrder.map(feature => {
    const axis = range[feature] ?? {};
    const unit = featureUnits[feature];
    const width = axis.width ?? (axis.high - axis.low);
    const center = axis.center ?? ((axis.low + axis.high) / 2);
    return `<tr>
      <th scope="row">${esc(featureLabels[feature])}</th>
      <td>${formatNumber(axis.low)} ~ ${formatNumber(axis.high)} ${esc(unit)}</td>
      <td>${formatNumber(center)} ${esc(unit)}</td>
      <td data-margin="${esc(feature)}">${formatNumber(width)} ${esc(unit)}</td>
    </tr>`;
  }).join("");
}

export function commonRangePanel(setup, options = {}) {
  const range = setup?.range ?? setup?.common_range ?? setup?.shared_range;
  if (!range) return "";
  const volume = setup.overlap_volume ?? setup.volume;
  const invalidReason = Array.isArray(setup.reasons) && setup.reasons[0]?.message;
  const showValidity = options.showValidity !== false;
  const validity = setup.valid === false && showValidity
    ? `<p class="setup-warning" data-setup-invalid>${esc(invalidReason || "签发核对：此机位范围已超出当前代表公差，请重算。")}</p>`
    : options.issued ? '<p class="setup-valid" data-setup-valid>签发时已核对机位有效。</p>' : "";
  return `<section class="common-setup" data-common-setup data-testid="common-range" ${options.print ? 'data-print-setup="true"' : ""}>
    <h2>${esc(options.title || "全册共用机位范围")}</h2>
    ${setup.paper ? `<p class="paper-note">全册用纸：${esc(paperNames[setup.paper] || setup.paper)}</p>` : ""}
    <div class="table-frame"><table>
      <thead><tr><th>项目</th><th>共用范围</th><th>建议机位中点</th><th>双向余量/交叠宽度</th></tr></thead>
      <tbody>${axisRows(range)}</tbody>
    </table></div>
    ${Number.isFinite(Number(volume)) ? `<p data-overlap-volume>交叠体积：<strong>${formatNumber(volume, 6)}</strong></p>` : ""}
    ${validity}
  </section>`;
}

function candidateOptions(plate, samples, entry) {
  const eligible = samples.filter(row => row.label !== null && row.label >= 0);
  if (!eligible.length) {
    return '<p class="setup-warning">当前版次没有簇内压痕，请先辨识密度。</p>';
  }
  return `<select data-lock-sample="${esc(plate)}" aria-label="${esc(plate)} 手选锁定样">
    ${eligible.map(row => `<option value="${esc(row.code)}" data-revision="${esc(row.revision ?? "")}"
      ${entry?.sample_code === row.code ? "selected" : ""}>
      ${esc(row.code)} · ${esc(paperNames[row.paper] || row.paper)} · R${esc(row.revision ?? "?")}
    </option>`).join("")}
  </select>`;
}

export function setupEditor({plates, samplesByPlate = {}, entries = [], selectedCodes = [], paper = "", editable = true, plan = null, planMessage = ""} = {}) {
  if (!editable) {
    return '<p class="paper-note">当前只可查阅试排与共用范围。</p>';
  }
  const entryByPlate = Object.fromEntries(entries.map(entry => [entry.plate_code, entry]));
  return `<form class="setup-editor" data-setup-form data-testid="setup-form">
    <h2>共用机位试排</h2>
    <p class="paper-note">勾选同册铜版；手选样可锁定，其余从当前簇内自动选择交叠体积最大的组合。试排不写入、不锁版，不耽误取样和换代表；改动和确认同时提交，过期方案退回重算。</p>
    <div class="setup-plate-list">
      ${plates.map(plate => {
        const entry = entryByPlate[plate.code];
        const checked = selectedCodes.includes(plate.code) ? "checked" : "";
        const locked = entry?.locked ? "checked" : "";
        return `<div class="setup-plate-row" data-plate-row="${esc(plate.code)}">
          <label class="setup-include"><input type="checkbox" name="plate_codes" value="${esc(plate.code)}" ${checked}>
            <strong>${esc(plate.code)}</strong><span>${esc(plate.title)}</span></label>
          <label class="setup-lock"><input type="checkbox" data-lock-check="${esc(plate.code)}" aria-label="锁定 ${esc(plate.code)} 的手选样" ${locked}> 手选锁定</label>
          ${candidateOptions(plate.code, samplesByPlate[plate.code]?.samples ?? [], entry)}
        </div>`;
      }).join("")}
    </div>
    <label>全册纸种
      <select name="paper">
        <option value="" ${paper ? "" : "selected"}>自动比较棉纸/破布浆纸</option>
        <option value="cotton" ${paper === "cotton" ? "selected" : ""}>棉纸</option>
        <option value="rag" ${paper === "rag" ? "selected" : ""}>破布浆纸</option>
      </select>
    </label>
    <label>统一装版提示（可选）<input name="note" maxlength="200" placeholder="例如：同一挡块，针位归零"></label>
    <div class="setup-actions">
      <button type="submit" data-trial-setup data-testid="trial-setup" aria-label="试排方案、重新计算共用机位">${plan ? "重新试排共用机位" : "试排共用机位"}</button>
      <button type="button" class="primary-action" data-confirm-setup data-testid="confirm-setup" aria-label="确认方案、确认拼版并一次性切换全册代表和共用范围">确认并一次性切换全册代表和共用范围</button>
    </div>
    <div data-plan-slot aria-live="polite">${plan ? planResult(plan, planMessage) : planResult(null)}</div>
  </form>`;
}

export function planResult(plan, staleMessage = "") {
  if (staleMessage) {
    return `<p class="setup-warning" data-stale-message>${esc(staleMessage)}</p>${planResult(plan)}`;
  }
  if (!plan) {
    return '<p class="setup-hint" data-plan-empty>尚未试排。可直接确认，系统会按当前勾选和锁定重算。</p>';
  }
  if (!plan.feasible) {
    const reasons = (plan.reasons ?? []).map(reason =>
      `<li>${esc(reason.message || "三项公差没有共同余量")}</li>`).join("");
    return `<div class="setup-warning" data-plan-invalid data-testid="setup-incomplete" role="alert">
      <strong>凑不齐三项都有余量的组合。</strong><p>原册代表会保留，不会被部分切换。</p>
      ${reasons ? `<ul>${reasons}</ul>` : ""}
    </div>`;
  }
  const token = plan.plan_token || plan.token || "";
  return `<div class="setup-plan-ready" data-setup-plan data-testid="setup-plan" data-feasible="true">
    <input type="hidden" data-plan-token value="${esc(token)}">
    <p><strong>试排成立</strong> · 全册使用${esc(paperNames[plan.paper] || plan.paper || "同种纸")}
       · 交叠体积最大：<strong data-overlap-volume>${formatNumber(plan.volume ?? plan.overlap_volume, 6)}</strong></p>
    <div class="table-frame"><table>
      <thead><tr><th>铜版</th><th>代表压痕</th><th>版次</th><th>锁定</th><th>压深</th><th>横移</th><th>针位</th></tr></thead>
      <tbody>${(plan.selections ?? []).map(item => `<tr>
        <td>${esc(item.plate_code)}</td>
        <td><strong>${esc(item.sample_code || item.code)}</strong></td>
        <td>R${esc(item.revision ?? "?")}</td>
        <td>${item.locked ? "手选锁定" : "自动最优"}</td>
        <td>${formatNumber(item.depth_um, 2)}</td>
        <td>${formatNumber(item.lateral_mm)}</td>
        <td>${formatNumber(item.pin_mm)}</td>
      </tr>`).join("")}</tbody>
    </table></div>
    ${commonRangePanel({range: plan.range, volume: plan.volume, paper: plan.paper}, {title: "预计共用范围"})}
    <p class="setup-hint">压深、横移、针位三项都得留出余量（交叠宽度严格大于零）；确认时服务端会再次重算并检查方案是否过期。</p>
  </div>`;
}

export function collectSetupForm(form) {
  const plateCodes = [...form.querySelectorAll('input[name="plate_codes"]:checked')].map(input => input.value);
  const locks = [];
  for (const code of plateCodes) {
    const row = form.querySelector(`[data-plate-row="${code}"]`);
    const check = row?.querySelector("[data-lock-check]");
    const select = row?.querySelector("[data-lock-sample]");
    if (check?.checked && select?.value) {
      const option = select.selectedOptions[0];
      locks.push({
        plate_code: code,
        sample_code: select.value,
        revision: option?.dataset.revision ? Number(option.dataset.revision) : undefined,
        locked: true,
      });
    }
  }
  const paper = form.querySelector('[name="paper"]')?.value || undefined;
  const note = form.querySelector('[name="note"]')?.value?.trim() || undefined;
  return {plate_codes: plateCodes, locks, paper, note};
}

export function syncLockSelects(form) {
  form.querySelectorAll("[data-lock-check]").forEach(check => {
    const code = check.dataset.lockCheck;
    const select = form.querySelector(`[data-lock-sample="${code}"]`);
    const sync = () => {
      if (select) {
        select.disabled = false;
        select.dataset.active = check.checked ? "true" : "false";
      }
    };
    check.addEventListener("change", () => {
      sync();
      form.dataset.dirty = "true";
    });
    select?.addEventListener("change", () => {
      check.checked = true;
      sync();
      form.dataset.dirty = "true";
    });
    sync();
  });
  form.addEventListener("input", () => { form.dataset.dirty = "true"; });
  form.addEventListener("change", event => {
    // The lock checkbox handler also marks the form; this catches all other edits.
    if (!event.target.matches?.("[data-lock-check]")) form.dataset.dirty = "true";
  });
}
