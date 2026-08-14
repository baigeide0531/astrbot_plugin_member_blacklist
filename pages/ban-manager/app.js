// 成员黑名单管理页 —— 通过 AstrBot Plugin Pages bridge 与后端通信。
// 后端 API 注册于 main.py 的 _register_web_apis()。
const bridge = window.AstrBotPluginPage;

const $ = (sel) => document.querySelector(sel);

let toastTimer = null;
function toast(message, type = "info") {
  const el = $("#toast");
  el.textContent = message;
  el.className = `toast show ${type}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.className = "toast"), 2600);
}

// 转义用户输入，防止 XSS
function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[c]));
}

// 清空操作采用“二次点击确认”（iframe 沙箱下原生 confirm 不可用）
let clearArmTimer = null;
function armClearButton() {
  const btn = $("#clearBtn");
  const hint = $("#clearHint");
  if (clearArmTimer) clearTimeout(clearArmTimer);
  btn.textContent = "再次点击确认清空";
  hint.textContent = "此操作将移除全部黑名单成员，不可撤销";
  btn.classList.add("armed");
  clearArmTimer = setTimeout(() => {
    btn.textContent = "清空黑名单";
    hint.textContent = "";
    btn.classList.remove("armed");
  }, 3000);
}

async function loadData() {
  try {
    const data = await bridge.apiGet("overview");
    $("#enabled").checked = !!data.enabled;
    $("#replyOnBlock").checked = !!data.reply_on_block;
    $("#blockMessage").value = data.block_message || "";
    renderList(data.items || []);
  } catch (err) {
    toast("加载数据失败：" + err.message, "error");
  }
}

function renderList(items) {
  const tbody = $("#tbody");
  $("#total").textContent = items.length;

  if (!items.length) {
    tbody.innerHTML =
      '<tr><td colspan="4" class="empty">黑名单为空，暂未禁用任何人。</td></tr>';
    return;
  }

  tbody.innerHTML = items
    .map(
      (it) => `
      <tr>
        <td class="qq">${esc(it.qq)}</td>
        <td>${esc(it.remark) || '<span class="muted">—</span>'}</td>
        <td class="muted">${esc(it.time) || "—"}</td>
        <td><button class="btn small danger ghost" data-qq="${esc(it.qq)}">移除</button></td>
      </tr>`
    )
    .join("");
}

async function saveConfig() {
  try {
    await bridge.apiPost("save_config", {
      enabled: $("#enabled").checked,
      reply_on_block: $("#replyOnBlock").checked,
      block_message: $("#blockMessage").value,
    });
    toast("设置已保存，立即生效", "success");
  } catch (err) {
    toast("保存失败：" + err.message, "error");
  }
}

async function addBan() {
  const qq = $("#qqInput").value.trim();
  const remark = $("#remarkInput").value.trim();
  if (!qq) {
    toast("请输入 QQ 号", "error");
    return;
  }
  if (!/^\d+$/.test(qq)) {
    toast("QQ 号必须是纯数字", "error");
    return;
  }

  try {
    const res = await bridge.apiPost("add", { qq, remark });
    $("#qqInput").value = "";
    $("#remarkInput").value = "";
    toast(
      res.existed ? `QQ ${qq} 已在黑名单，已更新备注` : `已禁止 QQ ${qq} 触发 AI`,
      "success"
    );
    await loadData();
  } catch (err) {
    toast("添加失败：" + err.message, "error");
  }
}

async function removeBan(qq) {
  try {
    await bridge.apiPost("remove", { qq });
    toast(`已解除对 QQ ${qq} 的禁止`, "success");
    await loadData();
  } catch (err) {
    toast("移除失败：" + err.message, "error");
  }
}

async function clearBan() {
  const btn = $("#clearBtn");
  if (!btn.classList.contains("armed")) {
    armClearButton();
    return;
  }
  clearTimeout(clearArmTimer);
  btn.disabled = true;
  try {
    const res = await bridge.apiPost("clear", {});
    toast(`已清空 ${res.count} 条黑名单记录`, "success");
    btn.textContent = "清空黑名单";
    btn.classList.remove("armed");
    $("#clearHint").textContent = "";
    await loadData();
  } catch (err) {
    toast("清空失败：" + err.message, "error");
  } finally {
    btn.disabled = false;
  }
}

function bindEvents() {
  $("#saveConfigBtn").addEventListener("click", saveConfig);
  $("#addBtn").addEventListener("click", addBan);
  $("#qqInput").addEventListener("keydown", (e) => e.key === "Enter" && addBan());
  $("#remarkInput").addEventListener("keydown", (e) => e.key === "Enter" && addBan());
  $("#clearBtn").addEventListener("click", clearBan);

  $("#tbody").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-qq]");
    if (btn) removeBan(btn.dataset.qq);
  });
}

async function init() {
  try {
    await bridge.ready();
  } catch {
    // bridge 异常时仍尝试加载，便于在独立环境下调试
  }
  bindEvents();
  await loadData();
}

init();
