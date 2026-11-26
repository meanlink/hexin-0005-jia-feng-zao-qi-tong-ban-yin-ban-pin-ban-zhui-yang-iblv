import { can, esc } from "../ui.js";
import { pressApi } from "./api.js";
import { action, chooser, feedback, intro, show, values } from "./layout.js";
import { binderStates } from "./labels.js";
import { folio } from "./sheet.js";
import { commonRangePanel, collectSetupForm, planResult, setupEditor, syncLockSelects } from "./setup.js";
import { keep, pick, selectedImprint } from "./state.js";

const bookForm = `<details><summary>建立另一册</summary><form data-new-book class="press-form">
  <label>册号<input name="code" maxlength="20" placeholder="B-27" required></label>
  <label>交接主题<input name="title" maxlength="100" required></label>
  <label>班次日期<input name="shift_date" type="date" required></label>
  <button>建立拼版册</button>
</form></details>`;

export async function binding(root) {
  const [books, plates] = await Promise.all([pressApi.books(), pressApi.plates()]);
  const chosen = pick("book", books, "B-26");
  const plate = pick("plate", plates, "C-14");
  const [draft, measured, ...sampleResults] = await Promise.all([
    pressApi.book(chosen.code),
    plate ? pressApi.samples(plate.code) : Promise.resolve({plate: null, samples: []}),
    ...plates.map(item => pressApi.samples(item.code).catch(() => null)),
  ]);
  const {binder, entries, setup} = draft;
  const samplesByPlate = Object.fromEntries(
    plates.map((item, index) => [item.code, sampleResults[index]]),
  );
  const eligible = measured.samples.filter(row => row.label !== null && row.label >= 0);
  const picked = selectedImprint(eligible);
  const writable = can("operator", "admin");
  const editable = writable && binder.state === "draft";
  const entryCodes = entries.map(entry => entry.plate_code);
  const platesWithCandidates = plates
    .filter(item => (samplesByPlate[item.code]?.samples ?? [])
      .some(row => row.label !== null && row.label >= 0))
    .map(item => item.code);
  const selectedCodes = entryCodes.length ? entryCodes : platesWithCandidates;
  const initialLocks = entries.filter(entry => entry.locked).map(entry => ({
    plate_code: entry.plate_code,
    sample_code: entry.sample_code,
    revision: entry.revision,
    locked: true,
  }));

  let plan = null;
  let planMessage = "";
  if (editable && selectedCodes.length) {
    try {
      plan = await pressApi.trialSetup(binder.code, {
        plate_codes: selectedCodes,
        locks: initialLocks,
        paper: setup?.paper || undefined,
      });
    } catch (error) {
      planMessage = error.message;
    }
  }

  root.classList.add("press-work");
  root.innerHTML = intro("代表留样与共用机位", "拼版台", "每块印版为本册留一枚当前簇内代表；试排全册同种纸的共用机位，确认后原子切换。")
    + `<div class="press-layout"><section>
      ${chooser("打开拼版册", "book", books, binder)}
      <h2>${esc(binder.title)} · ${binderStates[binder.state]}</h2>
      <p class="paper-note">${esc(binder.shift_date)} ｜ ${entries.length} 块印版</p>
      ${setup ? commonRangePanel(setup, {
        title: setup.confirmed_at ? "已确认全册共用范围" : "当前代表试算范围（确认后写入）",
        showValidity: binder.state === "draft",
      }) : ""}
      ${editable ? setupEditor({
        plates, samplesByPlate, entries, selectedCodes,
        paper: setup?.paper || plan?.paper || "", plan, planMessage,
      }) : ""}
      <h2>册页代表</h2>
      ${entries.map(entry => folio(entry, editable)).join("") || '<p class="empty">册页为空。可在上方勾选铜版试排，或从右侧逐版纳入代表。</p>'}
      ${editable && can("admin") ? '<button id="issue-book">签发拼版册</button>' : ""}
      ${binder.state === "issued" ? '<a class="button" href="/#handover">看交接册</a>' : ""}
    </section><aside class="press-pane"><h2>编排代表</h2>
    ${chooser("压印版", "plate", plates, measured.plate)}
    ${editable && eligible.length ? `<form data-reserve class="press-form">
      <label>簇内压痕<select name="sample_code">${eligible.map(row => `<option value="${esc(row.code)}"
        ${row.code === picked?.code ? "selected" : ""}>${esc(row.code)} · 簇 ${row.label + 1}</option>`).join("")}</select></label>
      <label>下班提示<input name="note" placeholder="靠右挡块，棉纸两张" maxlength="200" required></label>
      <label class="lock-entry"><input type="checkbox" name="locked"> 同时手选锁定</label>
      <button>纳入本册</button>
    </form>` : editable ? '<p>这块版当前没有簇内代表，<a href="/#density">前往密度描线</a>。</p>' : '<p>当前只可查阅本册。</p>'}
    ${writable ? bookForm : ""}${feedback}
    </aside></div>`;

  for (const select of root.querySelectorAll("[data-choose]")) select.onchange = async event => {
    keep(select.dataset.choose, event.target.value);
    if (select.dataset.choose === "plate") keep("imprint", "");
    try { await binding(root); }
    catch (error) { show(root, error.message); }
  };
  const complete = (control, operation, message) => action(root, control, async () => {
    await operation();
    await binding(root);
    show(root, message);
  });
  const add = root.querySelector("[data-reserve]");
  if (add) add.onsubmit = complete(add.querySelector("button"), () =>
    pressApi.reserve(binder.code, {
      ...values(add),
      plate_code: plate.code,
      revision: measured.plate.measurement_revision,
      locked: add.querySelector('[name="locked"]')?.checked || false,
    }),
  "已纳入本册。");
  for (const button of root.querySelectorAll("[data-remove]")) {
    button.onclick = complete(button, () => pressApi.remove(binder.code, button.dataset.remove), "已撤下，可替换其他代表。");
  }
  const issue = root.querySelector("#issue-book");
  if (issue) issue.onclick = complete(issue, () => pressApi.issue(binder.code), "拼版册已签发；签发时核对机位仍有效。");
  const create = root.querySelector("[data-new-book]");
  if (create) create.onsubmit = complete(create.querySelector("button"), async () => {
    const next = await pressApi.addBook(values(create));
    keep("book", next.code);
  }, "新册已经建立。");

  const setupForm = root.querySelector("[data-setup-form]");
  if (setupForm) {
    syncLockSelects(setupForm);
    const planSlot = setupForm.querySelector("[data-plan-slot]");
    const trialButton = setupForm.querySelector("[data-trial-setup]");
    const confirmButton = setupForm.querySelector("[data-confirm-setup]");

    const runTrial = async () => {
      const body = collectSetupForm(setupForm);
      trialButton.disabled = true;
      try {
        const nextPlan = await pressApi.trialSetup(binder.code, body);
        planSlot.innerHTML = planResult(nextPlan);
        trialButton.textContent = "重新试排共用机位";
        setupForm.dataset.dirty = "false";
        return nextPlan;
      } catch (error) {
        planSlot.innerHTML = planResult(null, error.message);
        throw error;
      } finally {
        trialButton.disabled = false;
      }
    };

    setupForm.onsubmit = event => action(root, trialButton, async () => {
      event.preventDefault();
      await runTrial();
      show(root, "试排完成；尚未改动原册。");
    })(event);

    confirmButton.onclick = async () => {
      const body = collectSetupForm(setupForm);
      const tokenInput = setupForm.querySelector("[data-plan-token]");
      if (tokenInput?.value && setupForm.dataset.dirty !== "true") {
        body.plan_token = tokenInput.value;
      }
      confirmButton.disabled = true;
      try {
        await pressApi.confirmSetup(binder.code, body);
        await binding(root);
        show(root, "已确认：全册代表和共用范围一次性切换完成。");
      } catch (error) {
        const fresh = error.data?.trial;
        if (fresh) {
          planSlot.innerHTML = planResult(fresh, error.message);
          setupForm.dataset.dirty = "false";
          show(root, error.message);
        } else {
          show(root, error.message);
        }
      } finally {
        confirmButton.disabled = false;
      }
    };
  }
}
