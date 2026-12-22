/* 声明式设备型号模板与一键实例化界面（工厂控制面 -> 配置 -> 设备模板）。
 * 所有新建模板、删除模板与一键实例化操作一律先写入草稿，经强校验与差异核对后自动备份发布。 */

(function () {
  const dp = {
    data: null,
    selectedId: null,
    showCreate: false,
    instantiateForId: null,
    impactMsg: null,
  };

  function el(id) { return document.getElementById(id); }

  async function load() {
    dp.data = await apiJson('/api/v1/device-profiles');
    const items = dp.data.items || [];
    if (!dp.selectedId || !items.some((p) => p.id === dp.selectedId)) {
      dp.selectedId = items.length ? items[0].id : null;
    }
    render();
  }

  const LOOKUP_NAME_ZH = {
    nutrunner_cycle_code: '拧紧控制器结果代码表',
    helium_leak_alarm_code: '氦质谱检漏仪告警代码表',
    material_lot_status_code: '物料批次状态代码表',
  };
  function zhLookupKey(k) { return LOOKUP_NAME_ZH[k] || k; }

  function render() {
    const root = el('deviceProfilesRoot');
    if (!root || !dp.data) return;
    const items = dp.data.items || [];
    const isRo = dp.data.isReadOnly;
    const sel = items.find((p) => p.id === dp.selectedId) || items[0] || null;

    const listRows = items
      .map((p) => {
        const active = sel && sel.id === p.id ? 'row-selected' : '';
        return `
          <tr class="${active} dp-row" data-pid="${escapeHtml(p.id)}" style="cursor:pointer;">
            <td>
              <div class="fw">${escapeHtml(p.name)}</div>
              <div class="hint tech-only"><code>${escapeHtml(p.id)}</code></div>
            </td>
            <td>${escapeHtml(zhAssetClass(p.assetClass))}</td>
            <td>${escapeHtml(zhProtocol(p.protocol))}</td>
            <td>${(p.portTemplates || []).length} 个端口</td>
            <td>${p.lookupMapKey ? `${escapeHtml(zhLookupKey(p.lookupMapKey))}<span class="tech-only"> (<code>${escapeHtml(p.lookupMapKey)}</code>)</span>` : '<span class="hint">无</span>'}</td>
            <td><span class="badge info">${p.instanceCount} 台</span></td>
          </tr>`;
      })
      .join('');

    const createDrawer = dp.showCreate
      ? `
      <div class="card">
        <div class="card-head">
          <h3>新建标准设备型号模板（先存入草稿 · 禁止脚本）</h3>
          <button id="btnCloseDpCreate" type="button" class="btn secondary sm">收起</button>
        </div>
        <form id="formCreateDeviceProfile">
          <div class="form-row">
            <label>模板标识 <input name="id" required placeholder="例如：dp-nutrunner-v2" /></label>
            <label>模板名称 <input name="name" required placeholder="高精度伺服拧紧枪模板" /></label>
            <label>设备类别
              <select name="assetClass">
                <option value="ElectricNutrunner">电动拧紧枪</option>
                <option value="HeliumLeakDetector">氦质谱检漏仪</option>
                <option value="GenericDevice">通用设备</option>
              </select>
            </label>
            <label>通信协议
              <select name="protocol">
                <option value="opc.tcp">工业标准总线（OPC UA）</option>
                <option value="mqtt">物联网消息（MQTT）</option>
                <option value="modbus.tcp">工业以太网（Modbus TCP）</option>
              </select>
            </label>
          </div>
          <div class="form-row">
            <label>默认通信端口 <input name="defaultPort" type="number" value="4840" min="1" max="65535" /></label>
            <label>绑定设备代码对照表
              <select name="lookupMapKey">
                <option value="">不绑定代码表</option>
                ${(dp.data.lookupMapKeys || []).map((k) => `<option value="${escapeHtml(k)}">${escapeHtml(zhLookupKey(k))}</option>`).join('')}
              </select>
            </label>
            <label>端口兼容测点（自动生成默认主端口）
              <select name="pointId">
                ${(dp.data.dataPoints || []).map((pt) => `<option value="${escapeHtml(pt.id)}">${escapeHtml(pt.pointName || pt.id)}</option>`).join('')}
              </select>
            </label>
            <label>端口地址规则模板<span class="tech-only">（支持 {device} 占位）</span>
              <input name="addressTemplate" required value="ns=2;s=Station3.{device}.Value" />
            </label>
          </div>
          <label>模板说明 <input name="description" placeholder="说明该型号设备的接入规范与用途" /></label>
          <div class="actions-inline" style="margin-top:8px;">
            <button type="submit" class="btn primary" ${isRo ? 'disabled' : ''}>校验并暂存模板草稿</button>
          </div>
        </form>
      </div>`
      : '';

    const instDrawer = dp.instantiateForId
      ? (() => {
          const target = items.find((x) => x.id === dp.instantiateForId);
          if (!target) return '';
          return `
          <div class="card">
            <div class="card-head">
              <h3>从「${escapeHtml(target.name)}」一键新建设备</h3>
              <button id="btnCloseDpInst" type="button" class="btn secondary sm">取消</button>
            </div>
            <div class="hint" style="margin-bottom:10px;">
              将按模板自动展开 <strong>${(target.portTemplates || []).length}</strong> 个采集端口并生成设备台账与连接，存入草稿后请在「设备连接」页查看或直接发布。
            </div>
            <form id="formInstantiateDevice">
              <input type="hidden" name="profileId" value="${escapeHtml(target.id)}" />
              <div class="form-row">
                <label>设备连接名称（必填） <input name="connectionName" required placeholder="SN-NUT-2026-09" /></label>
                <label>设备出厂序列号 <input name="assetSerialNumber" required placeholder="SN-NUT-2026-09" /></label>
                <label>设备位号标识<span class="tech-only">（占位符 {device} 值）</span> <input name="deviceToken" required placeholder="例如：Nutrunner09" /></label>
              </div>
              <div class="form-row">
                <label>设备主机地址 <input name="host" required value="127.0.0.1" /></label>
                <label>通信端口 <input name="port" type="number" required value="${escapeHtml(target.defaultPort || 4840)}" min="1" max="65535" /></label>
                <label>备机挂接工位（可选）
                  <select name="roleId">
                    <option value="">暂不挂接工位</option>
                    ${(dp.data.roles || []).map((r) => `<option value="${escapeHtml(r.id)}">${escapeHtml(r.displayName)}</option>`).join('')}
                  </select>
                </label>
              </div>
              <div class="actions-inline" style="margin-top:8px;">
                <button type="submit" class="btn primary" ${isRo ? 'disabled' : ''}>一键建档并暂存草稿</button>
              </div>
            </form>
          </div>`;
        })()
      : '';

    const detailHtml = sel
      ? `
      <div class="card">
        <div class="card-head">
          <div>
            <h3>${escapeHtml(sel.name)} <code class="tech-only" style="margin-left:6px;">${escapeHtml(sel.id)}</code></h3>
            <div class="hint">${escapeHtml(sel.description || '声明式物理设备模板')}</div>
          </div>
          <div class="actions-inline">
            <button id="btnOpenDpInst" type="button" class="btn primary sm" ${isRo ? 'disabled' : ''}>从此模板实例化设备</button>
            <button id="btnDeleteDp" type="button" class="btn danger sm" ${isRo ? 'disabled' : ''}>删除模板</button>
          </div>
        </div>
        ${dp.impactMsg ? `<div class="impact-box">${escapeHtml(dp.impactMsg)}</div>` : ''}
        <div class="kv-box" style="margin-bottom:12px;">
          <div><strong>设备类别：</strong>${escapeHtml(zhAssetClass(sel.assetClass))} · <strong>默认协议：</strong>${escapeHtml(zhProtocol(sel.protocol))}（端口 ${escapeHtml(sel.defaultPort)}）</div>
          <div><strong>专属代码对照表：</strong>${sel.lookupMapKey ? `${escapeHtml(zhLookupKey(sel.lookupMapKey))}（${sel.lookupCodeCount} 条语义翻译，仅翻译状态码不判公差）` : '未绑定'}</div>
          <div><strong>已建档实体设备（${sel.instanceCount} 台）：</strong>${(sel.instanceAssetIds || []).map((id) => escapeHtml(zhAssetName(id))).join(' · ') || '暂无'}</div>
        </div>
        <h4 class="subhead">端口模板清单</h4>
        <div class="table-wrap">
          <table>
            <thead><tr><th class="tech-only">端口标识</th><th>端口名称</th><th>兼容标准测点</th><th class="tech-only">地址模板</th></tr></thead>
            <tbody>
              ${(sel.portTemplates || [])
                .map(
                  (pt) => `
                <tr>
                  <td class="tech-only"><code>${escapeHtml(pt.portId)}</code></td>
                  <td class="fw">${escapeHtml(pt.portName)}</td>
                  <td>${escapeHtml(zhPointName(pt.pointId))}<span class="tech-only"> (<code>${escapeHtml(pt.pointId)}</code>)</span></td>
                  <td class="tech-only"><code>${escapeHtml(pt.addressTemplate)}</code></td>
                </tr>`
                )
                .join('')}
            </tbody>
          </table>
        </div>
        ${renderTechDetails('查看模板技术标识与协议详情', `<div>模板标识：<code>${escapeHtml(sel.id)}</code> · 代码表键值：<code>${escapeHtml(sel.lookupMapKey || '无')}</code></div><div>关联设备编码：<code>${escapeHtml((sel.instanceAssetIds || []).join(', ') || '无')}</code></div>`)}
      </div>`
      : '<div class="card"><div class="hint">暂无设备型号模板。</div></div>';

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">设备型号模板与一键实例化</h1>
          <div class="page-subtitle">把同型号物理设备的协议、端口清单与设备专属代码表沉淀为模板；新设备进场一键实例化，不修改 16 张核心业务单据。</div>
        </div>
        <div class="actions-inline">
          <button id="btnToggleDpCreate" type="button" class="btn primary" ${isRo ? 'disabled' : ''}>＋ 新建设备模板</button>
        </div>
      </div>

      ${createDrawer}
      ${instDrawer}

      <div class="split-master-detail">
        <div class="card list-card">
          <div class="card-head">
            <h3>设备型号模板库</h3>
            <span class="badge muted">${items.length} 套</span>
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>模板名称</th><th>类别</th><th>协议</th><th>端口</th><th>代码表</th><th>实例</th></tr></thead>
              <tbody>${listRows}</tbody>
            </table>
          </div>
        </div>
        <div>${detailHtml}</div>
      </div>
    `;

    el('btnToggleDpCreate').addEventListener('click', () => {
      dp.showCreate = !dp.showCreate;
      render();
    });
    const closeCreate = el('btnCloseDpCreate');
    if (closeCreate) {
      closeCreate.addEventListener('click', () => {
        dp.showCreate = false;
        render();
      });
    }
    root.querySelectorAll('.dp-row').forEach((row) => {
      row.addEventListener('click', () => {
        dp.selectedId = row.dataset.pid;
        dp.impactMsg = null;
        render();
      });
    });
    const openInst = el('btnOpenDpInst');
    if (openInst && sel) {
      openInst.addEventListener('click', () => {
        dp.instantiateForId = sel.id;
        render();
      });
    }
    const closeInst = el('btnCloseDpInst');
    if (closeInst) {
      closeInst.addEventListener('click', () => {
        dp.instantiateForId = null;
        render();
      });
    }
    const delBtn = el('btnDeleteDp');
    if (delBtn && sel) {
      delBtn.addEventListener('click', async () => {
        dp.impactMsg = null;
        try {
          await apiJson(`/api/v1/config/draft/device-profiles/${encodeURIComponent(sel.id)}`, { method: 'DELETE' });
          showToast(`已将删除模板 ${sel.id} 暂存至草稿`);
          await refreshAll();
        } catch (err) {
          dp.impactMsg = err.message;
          showToast(err.message, true);
          render();
        }
      });
    }

    const createForm = el('formCreateDeviceProfile');
    if (createForm) {
      createForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const fd = new FormData(createForm);
        const raw = Object.fromEntries(fd.entries());
        const payload = {
          id: raw.id,
          name: raw.name,
          assetClass: raw.assetClass,
          protocol: raw.protocol,
          defaultPort: Number(raw.defaultPort || 4840),
          lookupMapKey: raw.lookupMapKey || '',
          description: raw.description || '',
          portTemplates: [
            {
              portId: 'port-main',
              portName: '主采集端口',
              pointId: raw.pointId,
              addressTemplate: raw.addressTemplate,
            },
          ],
        };
        try {
          await apiJson('/api/v1/config/draft/device-profiles', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          });
          dp.showCreate = false;
          dp.selectedId = raw.id;
          showToast(`设备型号模板 ${raw.id} 已暂存至草稿`);
          await refreshAll();
        } catch (err) {
          showToast(err.message, true);
        }
      });
    }

    const instForm = el('formInstantiateDevice');
    if (instForm) {
      instForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const fd = new FormData(instForm);
        const raw = Object.fromEntries(fd.entries());
        const payload = {
          profileId: raw.profileId,
          connectionName: raw.connectionName,
          assetSerialNumber: raw.assetSerialNumber,
          deviceToken: raw.deviceToken,
          host: raw.host,
          port: Number(raw.port || 4840),
          roleId: raw.roleId || '',
        };
        try {
          const res = await apiJson('/api/v1/config/draft/connections/instantiate', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          });
          dp.instantiateForId = null;
          const info = res.instantiated || {};
          showToast(`已一键实例化 ${info.connectionName || ''}（${info.portCount || 0} 个端口），请在顶部确认草稿并发布`);
          await refreshAll();
        } catch (err) {
          showToast(err.message, true);
        }
      });
    }
  }

  window.DeviceProfiles = {
    load,
    onShow: async function () {
      if (!dp.data) await load();
      else render();
    },
  };
})();
