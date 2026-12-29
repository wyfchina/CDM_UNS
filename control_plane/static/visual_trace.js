/* BL-002 / v0.4 单件产品 3D 履历只读视图（零 CDN · 内置二进制 glTF 2.0 GLB 解析与 Canvas 3D 渲染 · 带文本回退）。 */
(function () {
  'use strict';

  const BOUNDARY_DISCLAIMER = '3D 视图为账本快照的派生展示，不构成制造事实或质量裁定';

  const STATUS_COLORS = {
    pass: { fill: '#22c55e', stroke: '#15803d', badge: 'ok' },
    failed: { fill: '#ef4444', stroke: '#991b1b', badge: 'danger' },
    no_data: { fill: '#94a3b8', stroke: '#475569', badge: 'muted' },
    neutral: { fill: '#64748b', stroke: '#334155', badge: 'info' },
  };

  const state = {
    products: [],
    selectedSn: '',
    inputSn: '',
    viewData: null,
    traceData: null,
    glbMeshes: null,
    glbError: null,
    selectedNodeName: '',
    cameraPreset: 'overview',
    loading: false,
    error: null,
    yaw: 0.48,
    pitch: 0.38,
    zoom: 1.0,
    hitRegions: [],
  };

  function rootEl() {
    return document.getElementById('visualTraceRoot');
  }

  function statusMeta(status) {
    return STATUS_COLORS[status] || STATUS_COLORS.no_data;
  }

  function statusText(status) {
    if (typeof zhVisualStatus === 'function') return zhVisualStatus(status);
    return { pass: '合格', failed: '超差 / 存在未关闭异常', no_data: '暂无数据', neutral: '纯结构示意' }[status] || '暂无数据';
  }

  /* 零外链二进制 glTF 2.0（.glb）解析器：提取节点名、三角形顶点与索引 */
  function parseGlbMeshes(arrayBuffer) {
    if (!(arrayBuffer instanceof ArrayBuffer) || arrayBuffer.byteLength < 20) {
      throw new Error('模型文件长度无效');
    }
    const view = new DataView(arrayBuffer);
    const magic = view.getUint32(0, true);
    const version = view.getUint32(4, true);
    if (magic !== 0x46546c67 || version !== 2) {
      throw new Error('仅支持二进制 glTF 2.0 模型文件');
    }
    let offset = 12;
    let gltfJson = null;
    let binSlice = null;
    while (offset < arrayBuffer.byteLength) {
      const chunkLen = view.getUint32(offset, true);
      const chunkType = view.getUint32(offset + 4, true);
      offset += 8;
      if (offset + chunkLen > arrayBuffer.byteLength) break;
      if (chunkType === 0x4e4f534a) {
        const text = new TextDecoder('utf-8').decode(new Uint8Array(arrayBuffer, offset, chunkLen));
        gltfJson = JSON.parse(text);
      } else if (chunkType === 0x004e4942) {
        binSlice = new DataView(arrayBuffer, offset, chunkLen);
      }
      offset += chunkLen;
    }
    if (!gltfJson || !binSlice) {
      throw new Error('模型文件缺少结构或几何数据块');
    }
    const accessors = gltfJson.accessors || [];
    const bufferViews = gltfJson.bufferViews || [];
    const meshes = gltfJson.meshes || [];
    const out = [];

    (gltfJson.nodes || []).forEach((node) => {
      if (node.mesh == null || !meshes[node.mesh]) return;
      const prim = (meshes[node.mesh].primitives || [])[0];
      if (!prim || prim.attributes == null || prim.attributes.POSITION == null) return;
      const posAcc = accessors[prim.attributes.POSITION];
      const posView = bufferViews[posAcc.bufferView];
      const posBase = (posView.byteOffset || 0) + (posAcc.byteOffset || 0);
      const verts = [];
      for (let i = 0; i < posAcc.count; i += 1) {
        const b = posBase + i * 12;
        verts.push([
          binSlice.getFloat32(b, true),
          binSlice.getFloat32(b + 4, true),
          binSlice.getFloat32(b + 8, true),
        ]);
      }
      const tris = [];
      if (prim.indices != null) {
        const idxAcc = accessors[prim.indices];
        const idxView = bufferViews[idxAcc.bufferView];
        const idxBase = (idxView.byteOffset || 0) + (idxAcc.byteOffset || 0);
        const step = idxAcc.componentType === 5125 ? 4 : 2;
        for (let i = 0; i + 2 < idxAcc.count; i += 3) {
          const readIdx = (k) => (step === 4
            ? binSlice.getUint32(idxBase + k * 4, true)
            : binSlice.getUint16(idxBase + k * 2, true));
          tris.push([readIdx(i), readIdx(i + 1), readIdx(i + 2)]);
        }
      }
      out.push({ nodeName: String(node.name || ''), verts, tris });
    });
    return out;
  }

  function applyCameraPreset(preset) {
    state.cameraPreset = preset || 'overview';
    if (preset === 'tightening_closeup') {
      state.yaw = 0.65;
      state.pitch = 0.34;
      state.zoom = 1.38;
    } else if (preset === 'leak_closeup') {
      state.yaw = -0.68;
      state.pitch = 0.34;
      state.zoom = 1.38;
    } else {
      state.yaw = 0.48;
      state.pitch = 0.38;
      state.zoom = 1.0;
    }
    drawCanvas3D();
  }

  function drawCanvas3D() {
    const canvas = document.getElementById('visualTraceCanvas');
    if (!canvas || !state.glbMeshes || !state.viewData) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const w = canvas.width;
    const h = canvas.height;
    const isLight = document.documentElement.getAttribute('data-theme') === 'light';
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = isLight ? '#edf2f7' : '#0f1720';
    ctx.fillRect(0, 0, w, h);

    const nodesByName = {};
    (state.viewData.nodes || []).forEach((n) => { nodesByName[n.nodeName] = n; });

    const cosY = Math.cos(state.yaw);
    const sinY = Math.sin(state.yaw);
    const cosP = Math.cos(state.pitch);
    const sinP = Math.sin(state.pitch);
    const scale = Math.min(w, h) * 0.42 * state.zoom;
    const cx = w / 2;
    const cy = h * 0.62;

    function project(v) {
      const tx = v[0];
      const ty = v[1] - 0.52;
      const tz = v[2];
      const rx = tx * cosY - tz * sinY;
      const rz = tx * sinY + tz * cosY;
      const ry = ty * cosP - rz * sinP;
      const depth = ty * sinP + rz * cosP + 3.2;
      const k = scale * (2.6 / Math.max(0.6, depth));
      return { x: cx + rx * k, y: cy - ry * k, z: depth };
    }

    // 绘制简单地面参考网格
    ctx.strokeStyle = isLight ? 'rgba(100,116,139,0.2)' : 'rgba(148,163,184,0.14)';
    ctx.lineWidth = 1;
    for (let g = -2; g <= 2; g += 1) {
      const p1 = project([g * 0.5, 0.0, -1.0]);
      const p2 = project([g * 0.5, 0.0, 1.0]);
      ctx.beginPath(); ctx.moveTo(p1.x, p1.y); ctx.lineTo(p2.x, p2.y); ctx.stroke();
      const p3 = project([-1.0, 0.0, g * 0.5]);
      const p4 = project([1.0, 0.0, g * 0.5]);
      ctx.beginPath(); ctx.moveTo(p3.x, p3.y); ctx.lineTo(p4.x, p4.y); ctx.stroke();
    }

    const faces = [];
    const bounds = {};
    state.glbMeshes.forEach((mesh) => {
      const nodeInfo = nodesByName[mesh.nodeName] || { status: 'neutral', displayName: mesh.nodeName };
      const palette = statusMeta(nodeInfo.status);
      const isSelected = mesh.nodeName === state.selectedNodeName;
      const projected = mesh.verts.map(project);
      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity, sumZ = 0;
      projected.forEach((p) => {
        if (p.x < minX) minX = p.x;
        if (p.x > maxX) maxX = p.x;
        if (p.y < minY) minY = p.y;
        if (p.y > maxY) maxY = p.y;
        sumZ += p.z;
      });
      bounds[mesh.nodeName] = {
        nodeName: mesh.nodeName,
        displayName: nodeInfo.displayName || mesh.nodeName,
        status: nodeInfo.status || 'neutral',
        minX, maxX, minY, maxY,
        avgZ: projected.length ? sumZ / projected.length : 0,
      };
      mesh.tris.forEach((tri) => {
        const a = projected[tri[0]];
        const b = projected[tri[1]];
        const c = projected[tri[2]];
        if (!a || !b || !c) return;
        faces.push({
          a, b, c,
          z: (a.z + b.z + c.z) / 3,
          fill: palette.fill,
          stroke: isSelected ? '#facc15' : palette.stroke,
          selected: isSelected,
          nodeName: mesh.nodeName,
        });
      });
    });

    faces.sort((u, v) => v.z - u.z);
    faces.forEach((f) => {
      ctx.beginPath();
      ctx.moveTo(f.a.x, f.a.y);
      ctx.lineTo(f.b.x, f.b.y);
      ctx.lineTo(f.c.x, f.c.y);
      ctx.closePath();
      ctx.globalAlpha = f.selected ? 0.92 : 0.72;
      ctx.fillStyle = f.fill;
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.lineWidth = f.selected ? 2.1 : 1;
      ctx.strokeStyle = f.stroke;
      ctx.stroke();
    });

    // 绘制节点文字标签（不只依赖颜色区分）
    state.hitRegions = Object.values(bounds).sort((u, v) => u.avgZ - v.avgZ);
    ctx.font = '12px sans-serif';
    state.hitRegions.forEach((b) => {
      const lx = (b.minX + b.maxX) / 2;
      const ly = Math.max(16, b.minY - 8);
      const label = `${b.displayName}（${statusText(b.status)}）`;
      const tw = ctx.measureText(label).width + 12;
      ctx.fillStyle = isLight ? 'rgba(255,255,255,0.9)' : 'rgba(15,23,32,0.86)';
      ctx.fillRect(lx - tw / 2, ly - 13, tw, 18);
      ctx.strokeStyle = b.nodeName === state.selectedNodeName ? '#facc15' : statusMeta(b.status).fill;
      ctx.lineWidth = 1.2;
      ctx.strokeRect(lx - tw / 2, ly - 13, tw, 18);
      ctx.fillStyle = isLight ? '#0f172a' : '#f1f5f9';
      ctx.textAlign = 'center';
      ctx.fillText(label, lx, ly);
    });
  }

  function bindCanvasInteractions() {
    const canvas = document.getElementById('visualTraceCanvas');
    if (!canvas) return;
    let dragging = false;
    let moved = false;
    let startX = 0;
    let startY = 0;
    let baseYaw = 0;
    let basePitch = 0;

    canvas.addEventListener('pointerdown', (e) => {
      dragging = true;
      moved = false;
      startX = e.clientX;
      startY = e.clientY;
      baseYaw = state.yaw;
      basePitch = state.pitch;
    });
    canvas.addEventListener('pointermove', (e) => {
      if (!dragging) return;
      const dx = e.clientX - startX;
      const dy = e.clientY - startY;
      if (Math.hypot(dx, dy) > 4) moved = true;
      state.yaw = baseYaw + dx * 0.01;
      state.pitch = Math.max(-1.0, Math.min(1.2, basePitch + dy * 0.01));
      drawCanvas3D();
    });
    canvas.addEventListener('pointerup', (e) => {
      const wasDrag = moved;
      dragging = false;
      if (!wasDrag) {
        const rect = canvas.getBoundingClientRect();
        const px = ((e.clientX - rect.left) / rect.width) * canvas.width;
        const py = ((e.clientY - rect.top) / rect.height) * canvas.height;
        const hit = state.hitRegions.find((r) => px >= r.minX - 6 && px <= r.maxX + 6 && py >= r.minY - 22 && py <= r.maxY + 6);
        if (hit) {
          state.selectedNodeName = hit.nodeName;
          render();
        }
      }
    });
    canvas.addEventListener('wheel', (e) => {
      e.preventDefault();
      state.zoom = Math.max(0.6, Math.min(2.4, state.zoom + (e.deltaY < 0 ? 0.12 : -0.12)));
      drawCanvas3D();
    }, { passive: false });
  }

  function renderTimelineAndNodes(nodes) {
    if (!nodes || !nodes.length) {
      return '<div class="hint">暂无绑定的工位节点。</div>';
    }
    return `
      <div class="visual-trace-node-list">
        ${nodes.map((n) => {
          const meta = statusMeta(n.status);
          const active = n.nodeName === state.selectedNodeName;
          return `
            <button type="button" class="visual-node-btn ${active ? 'active' : ''}" data-visual-node="${escapeHtml(n.nodeName)}">
              <div class="visual-node-btn-head">
                <strong>${escapeHtml(n.displayName)}</strong>
                <span class="badge ${meta.badge}">${escapeHtml(statusText(n.status))}</span>
              </div>
              <div class="hint">
                实测 ${(n.refs && n.refs.parameterRecordIds || []).length} · 检验 ${(n.refs && n.refs.inspectionRecordIds || []).length} · 异常 ${(n.refs && n.refs.nonconformanceIds || []).length}
              </div>
              <div class="tech-only"><code>${escapeHtml(n.nodeName)}</code></div>
            </button>`;
        }).join('')}
      </div>
    `;
  }

  function renderFallbackTable(nodes) {
    const rows = (nodes || []).map((n) => {
      const meta = statusMeta(n.status);
      return `
        <tr data-visual-node="${escapeHtml(n.nodeName)}" style="cursor:pointer;">
          <td class="fw">${escapeHtml(n.displayName)}</td>
          <td><span class="badge ${meta.badge}">${escapeHtml(statusText(n.status))}</span></td>
          <td>${(n.refs && n.refs.parameterRecordIds || []).length}</td>
          <td>${(n.refs && n.refs.inspectionRecordIds || []).length}</td>
          <td>${(n.refs && n.refs.materialConsumptionIds || []).length}</td>
          <td>${(n.refs && n.refs.nonconformanceIds || []).length}</td>
        </tr>`;
    }).join('');
    return `
      <div class="table-wrap">
        <table>
          <thead><tr><th>工位 / 部件节点</th><th>派生状态</th><th>过程参数</th><th>质量检验</th><th>物料消耗</th><th>异常单</th></tr></thead>
          <tbody>${rows || '<tr><td colspan="6" class="empty-cell">暂无节点数据。</td></tr>'}</tbody>
        </table>
      </div>`;
  }

  function renderNodeFacts(node) {
    if (!node) return '<div class="hint">请从左侧列表或 3D 视图选择任意节点。</div>';
    const meta = statusMeta(node.status);
    const preview = node.factsPreview || {};
    const params = preview.parameters || [];
    const insps = preview.inspections || [];
    const ncrs = preview.nonconformances || [];
    const cons = preview.materialConsumptions || [];

    const paramHtml = params.length
      ? params.map((p) => `
          <div class="visual-fact-item">
            <strong>${escapeHtml(typeof zhPointName === 'function' ? zhPointName(p.pointId) : '测量项')}</strong>：
            ${escapeHtml(p.measuredValue ?? '-')} ${escapeHtml(p.engineeringUnit || '')}
            <span class="badge ${String(p.resultCode).toUpperCase() === 'FAIL' ? 'danger' : 'ok'}">${escapeHtml(typeof zhResultCode === 'function' ? zhResultCode(p.resultCode) : (p.resultCode || '-'))}</span>
          </div>`).join('')
      : '<div class="hint">暂无关联过程实测记录（未记为通过）。</div>';

    const inspHtml = insps.length
      ? insps.map((i) => `<div class="visual-fact-item">检验结论：<span class="badge ${String(i.inspectionResult).toUpperCase() === 'FAIL' ? 'danger' : 'ok'}">${escapeHtml(typeof zhResultCode === 'function' ? zhResultCode(i.inspectionResult) : (i.inspectionResult || '-'))}</span> ${escapeHtml(i.summaryNote || '')}</div>`).join('')
      : '<div class="hint">暂无关联质量检验记录。</div>';

    const ncrHtml = ncrs.length
      ? ncrs.map((n) => `<div class="visual-fact-item">异常单状态：<span class="badge ${String(n.ncrStatus).toUpperCase() === 'CLOSED' ? 'ok' : 'danger'}">${escapeHtml(typeof zhNcrStatus === 'function' ? zhNcrStatus(n.ncrStatus) : (n.ncrStatus || '-'))}</span>${n.disposition ? ` · 处置：${escapeHtml(typeof zhDisposition === 'function' ? zhDisposition(n.disposition) : n.disposition)}` : ''}</div>`).join('')
      : '<div class="hint">暂无关联不合格品单。</div>';

    const conHtml = cons.length
      ? cons.map((c) => `<div class="visual-fact-item">批次：${escapeHtml(c.materialLotId || '-')} · 用量：${escapeHtml(c.consumedQuantity ?? '-')} ${escapeHtml(c.unitOfMeasure || '')}</div>`).join('')
      : '<div class="hint">暂无关联物料消耗记录。</div>';

    return `
      <div class="visual-node-detail-head">
        <strong>${escapeHtml(node.displayName)}</strong>
        <span class="badge ${meta.badge}">${escapeHtml(statusText(node.status))}</span>
      </div>
      <h4 class="subhead">过程实测记录</h4>${paramHtml}
      <h4 class="subhead">质量检验记录</h4>${inspHtml}
      <h4 class="subhead">异常处置单</h4>${ncrHtml}
      <h4 class="subhead">物料消耗记录</h4>${conHtml}
      ${renderTechDetails(
        '查看节点技术关联（绑定编码 / 引用 ID）',
        `<div><strong>节点名：</strong><code>${escapeHtml(node.nodeName)}</code></div>
         <pre class="code-box" style="margin-top:6px;">${escapeHtml(JSON.stringify(node.refs || {}, null, 2))}</pre>`
      )}
    `;
  }

  function render() {
    const root = rootEl();
    if (!root) return;

    const productChips = (state.products || []).map((p) => {
      const active = p.productSnId === state.selectedSn;
      return `<button type="button" class="chip-btn ${active ? 'active' : ''}" data-visual-sn="${escapeHtml(p.productSnId)}">${escapeHtml(p.productSnId)}</button>`;
    }).join('');

    const headerHtml = `
      <div class="page-header">
        <div>
          <h1 class="page-title">单件 3D 履历</h1>
          <div class="page-subtitle">将账本中的单件追溯事实只读映射至工位示意模型，支持点选部件核查证据与文本回退</div>
        </div>
        <div class="actions-inline">
          <input id="visualSnInput" type="text" value="${escapeHtml(state.inputSn || state.selectedSn)}" placeholder="输入产品序列号…" style="width:200px;" />
          <button type="button" id="btnLoadVisualTrace" class="btn primary sm">查看 3D 履历</button>
        </div>
      </div>
      <div class="visual-boundary-banner">
        <strong>边界声明：</strong>${escapeHtml(BOUNDARY_DISCLAIMER)}
      </div>
      ${productChips ? `<div class="chip-row" style="margin-bottom:12px;">${productChips}</div>` : ''}
    `;

    if (state.loading) {
      root.innerHTML = `${headerHtml}<div class="card"><div class="hint">正在只读加载单件 3D 履历视图与示意模型…</div></div>`;
      bindHeaderEvents();
      return;
    }

    if (state.error) {
      root.innerHTML = `${headerHtml}<div class="card">${renderApiErrorBox(state.error)}</div>`;
      bindHeaderEvents();
      return;
    }

    if (!state.viewData) {
      root.innerHTML = `${headerHtml}<div class="card"><div class="hint">请选择上方已有产品序列号，或手动输入序列号后点击「查看 3D 履历」。</div></div>`;
      bindHeaderEvents();
      return;
    }

    const v = state.viewData;
    const nodes = v.nodes || [];
    if (!state.selectedNodeName || !nodes.some((n) => n.nodeName === state.selectedNodeName)) {
      state.selectedNodeName = nodes.length ? nodes[0].nodeName : '';
    }
    const selectedNode = nodes.find((n) => n.nodeName === state.selectedNodeName) || null;
    const camButtons = (v.cameras || []).map((c) => {
      const label = { overview: '总览视角', tightening_closeup: '拧紧特写', leak_closeup: '氦检漏特写' }[c.preset] || c.preset;
      return `<button type="button" class="btn secondary sm ${state.cameraPreset === c.preset ? 'active' : ''}" data-visual-cam="${escapeHtml(c.preset)}">${escapeHtml(label)}</button>`;
    }).join('');

    const centerContent = state.glbMeshes && !state.glbError
      ? `<canvas id="visualTraceCanvas" class="visual-trace-canvas" width="680" height="420" aria-label="单件产品 3D 履历交互示意模型"></canvas>
         <div class="hint" style="margin-top:6px;">拖拽旋转 · 滚轮缩放 · 点击节点高亮并查看右侧证据；${escapeHtml((v.asset && v.asset.illustrativeNote) || '示意模型')}</div>`
      : `<div class="api-error-box" style="margin-bottom:10px;">示意模型暂不可用（${escapeHtml(state.glbError || '未加载')}），已自动回退为结构化事实表格。</div>${renderFallbackTable(nodes)}`;

    root.innerHTML = `
      ${headerHtml}
      <div class="visual-trace-grid">
        <div class="card">
          <div class="card-head"><h3>工位节点与状态</h3><span class="hint">${nodes.length} 项</span></div>
          ${renderTimelineAndNodes(nodes)}
        </div>

        <div class="card">
          <div class="card-head">
            <h3>${escapeHtml((v.asset && v.asset.title) || '工位示意模型')}</h3>
            <div class="actions-inline">${camButtons}</div>
          </div>
          <div class="visual-legend">
            <span class="badge ok">合格</span>
            <span class="badge danger">超差 / 存在未关闭异常</span>
            <span class="badge muted">暂无数据</span>
            <span class="badge info">纯结构示意</span>
          </div>
          ${centerContent}
        </div>

        <div class="card">
          <div class="card-head"><h3>节点事实明细</h3></div>
          <div id="visualNodeDetail">${renderNodeFacts(selectedNode)}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><h3>文本回退与汇总清单</h3><span class="hint">单件：${escapeHtml(v.productSnId)} · 工单：${escapeHtml(v.workOrderCode || '-')}</span></div>
        ${renderFallbackTable(nodes)}
        ${renderTechDetails(
          '查看快照指纹、模型版本与原始视图契约',
          `<div><strong>快照指纹（排除生成时间）：</strong><code>${escapeHtml(v.sourceSnapshotSha256 || '-')}</code></div>
           <div><strong>模型资产版本：</strong><code>${escapeHtml((v.asset && v.asset.assetId) || '-')}@${escapeHtml((v.asset && v.asset.assetVersion) || '-')}</code></div>
           <div><strong>模型文件哈希：</strong><code>${escapeHtml((v.asset && v.asset.modelSha256) || '-')}</code></div>
           <div><strong>视图接口：</strong><code>GET /api/v1/visualization/products/${escapeHtml(v.productSnId)}</code></div>
           <pre class="code-box" style="margin-top:8px;">${escapeHtml(JSON.stringify(v, null, 2))}</pre>`
        )}
      </div>
    `;

    bindHeaderEvents();
    root.querySelectorAll('[data-visual-node]').forEach((el) => {
      el.addEventListener('click', () => {
        state.selectedNodeName = el.getAttribute('data-visual-node') || '';
        const node = nodes.find((n) => n.nodeName === state.selectedNodeName);
        if (node && node.cameraPreset) applyCameraPreset(node.cameraPreset);
        render();
      });
    });
    root.querySelectorAll('[data-visual-cam]').forEach((btn) => {
      btn.addEventListener('click', () => {
        applyCameraPreset(btn.getAttribute('data-visual-cam'));
        render();
      });
    });
    bindCanvasInteractions();
    drawCanvas3D();
  }

  function bindHeaderEvents() {
    const input = document.getElementById('visualSnInput');
    if (input) {
      input.addEventListener('input', (e) => { state.inputSn = e.target.value; });
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') loadProduct(input.value.trim());
      });
    }
    const btn = document.getElementById('btnLoadVisualTrace');
    if (btn) {
      btn.addEventListener('click', () => {
        const val = document.getElementById('visualSnInput')?.value.trim() || '';
        if (val) loadProduct(val);
      });
    }
    const root = rootEl();
    if (root) {
      root.querySelectorAll('[data-visual-sn]').forEach((chip) => {
        chip.addEventListener('click', () => loadProduct(chip.getAttribute('data-visual-sn') || ''));
      });
    }
  }

  async function loadProducts() {
    try {
      const res = await apiJson('/api/v1/traceability/products');
      state.products = res.items || [];
      if (!state.selectedSn && state.products.length) {
        state.selectedSn = state.products[0].productSnId;
        state.inputSn = state.selectedSn;
      }
    } catch (_) {
      state.products = [];
    }
  }

  async function loadProduct(productSnId) {
    if (!productSnId) return;
    state.selectedSn = productSnId;
    state.inputSn = productSnId;
    state.loading = true;
    state.error = null;
    state.glbMeshes = null;
    state.glbError = null;
    render();
    try {
      const [viewData, traceData] = await Promise.all([
        apiJson(`/api/v1/visualization/products/${encodeURIComponent(productSnId)}`),
        apiJson(`/api/v1/traceability/products/${encodeURIComponent(productSnId)}`).catch(() => null),
      ]);
      state.viewData = viewData;
      state.traceData = traceData;
      if (viewData.asset && viewData.asset.modelUrl) {
        try {
          const resp = await fetch(viewData.asset.modelUrl);
          if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
          const buf = await resp.arrayBuffer();
          state.glbMeshes = parseGlbMeshes(buf);
        } catch (modelErr) {
          state.glbError = modelErr.message || '模型加载失败';
        }
      }
    } catch (err) {
      state.viewData = null;
      state.error = err;
    } finally {
      state.loading = false;
      render();
    }
  }

  document.addEventListener('cdm:view-mode-changed', (evt) => {
    if (evt && evt.detail && evt.detail.activeTab === 'visual-trace') render();
  });

  window.VisualTraceUI = {
    loadProduct,
    onShow: async function () {
      await loadProducts();
      if (state.selectedSn) {
        await loadProduct(state.selectedSn);
      } else {
        render();
      }
    },
  };
})();
