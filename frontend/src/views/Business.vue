<!-- 业务视图（P1）：业务链列表 + SVG 依赖画布 + Dify 式侧弹配置面板
  链 = 节点（设备/应用）+ 有向依赖边；状态由后端传播引擎现算，画布按 state.final 着色。
  保存为整体 PUT：新建节点用负数临时 id，边引用同批负 id，后端映射真实 id。 -->
<template>
  <div class="page-container">
    <!-- ========== 链列表视图 ========== -->
    <template v-if="mode === 'list'">
      <PageHeader title="业务视图" desc="以依赖图定义业务服务：设备节点绑定主机与模板，应用节点绑定主机监控项；支持监控项级依赖关联，故障沿依赖边传播，定位业务短板。">
        <template #actions>
          <el-button type="primary" size="small" @click="openCreate">
            <el-icon><Plus /></el-icon> 新建链
          </el-button>
        </template>
      </PageHeader>

      <el-alert type="info" :closable="false" show-icon style="margin-bottom:12px"
        title="业务链由设备节点 / 应用节点与有向依赖边组成：状态由后端传播引擎实时计算，故障沿依赖边传播并定位业务短板。点击链名称进入画布编排。" />

      <el-table :data="chains" v-loading="listLoading" stripe style="width:100%"
        :row-class-name="() => 'clickable-row'" @row-click="(row: BizChainListItem) => openCanvas(row.id)">
        <el-table-column label="链名称" min-width="180">
          <template #default="{ row }">
            <span style="font-weight:600">{{ row.name }}</span>
            <el-tag v-if="row.critical" size="small" type="danger" style="margin-left:6px">核心</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="描述" min-width="220" show-overflow-tooltip>
          <template #default="{ row }">
            <span v-if="row.description">{{ row.description }}</span>
            <span v-else style="color:var(--c-text-muted)">暂无描述</span>
          </template>
        </el-table-column>
        <el-table-column label="当前状态" width="170">
          <template #default="{ row }">
            <span class="status-chip">
              <span class="status-dot" :style="{ background: sevColor(row.status.status) }"></span>
              {{ sevText(row.status.status) }}
              <template v-if="row.status.score != null"> · {{ Math.round(row.status.score) }} 分</template>
            </span>
          </template>
        </el-table-column>
        <el-table-column label="节点数" width="90" align="center">
          <template #default="{ row }"><span class="mono">{{ row.node_count }}</span></template>
        </el-table-column>
        <el-table-column label="短板节点" min-width="160">
          <template #default="{ row }">
            <span v-if="row.status.blame_node_id != null">{{ blameName(row) }}</span>
            <span v-else style="color:var(--c-text-muted)">—</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="150" fixed="right">
          <template #default="{ row }">
            <div class="cell-ops" @click.stop>
              <el-button link type="primary" @click="openCanvas(row.id)">进入画布</el-button>
              <el-button link type="danger" @click="removeChain(row)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!listLoading && !chains.length" description="还没有业务链，点击右上角「新建链」开始定义业务依赖图" />
    </template>

    <!-- ========== 画布视图 ========== -->
    <template v-else>
      <PageHeader :title="detail?.name || '业务链'" :desc="detail?.description || undefined">
        <template #actions>
          <span class="status-chip canvas-status">
            <span class="status-dot" :style="{ background: sevColor(chainStatus.status) }"></span>
            {{ sevText(chainStatus.status) }}
            <template v-if="chainStatus.score != null"> · {{ Math.round(chainStatus.score) }} 分</template>
            <template v-if="blameNodeName"> · 短板：{{ blameNodeName }}</template>
          </span>
          <el-tag v-if="dirty" size="small" type="warning">未保存</el-tag>
          <el-button size="small" @click="addNode('device')">+ 设备节点</el-button>
          <el-button size="small" @click="addNode('application')">+ 应用节点</el-button>
          <el-button size="small" @click="selection = { kind: 'chain', id: chainId! }">链设置</el-button>
          <el-button size="small" :loading="statusLoading" @click="refreshStatus">刷新状态</el-button>
          <el-button size="small" type="primary" :loading="saving" :disabled="!dirty" @click="save">保存</el-button>
          <el-button size="small" @click="backToList">返回</el-button>
        </template>
      </PageHeader>

      <el-alert type="info" :closable="false" show-icon style="margin-bottom:12px"
        title="拖动节点调整布局；从节点四边圆点拖到另一节点建立依赖（source 依赖 target）；点边可配线型（直线/自然曲线）与线条样式；点节点/边在右侧配置，点空白收起面板。" />

      <div v-loading="canvasLoading" class="canvas-wrap">
        <svg v-if="detail" ref="svgEl" :width="canvasW" :height="canvasH" class="biz-canvas">
          <defs>
            <marker id="biz-arrow" markerWidth="9" markerHeight="9" refX="7.5" refY="4.5" orient="auto">
              <path d="M0,0 L9,4.5 L0,9 z" class="arrow-head" />
            </marker>
            <marker id="biz-arrow-weak" markerWidth="9" markerHeight="9" refX="7.5" refY="4.5" orient="auto">
              <path d="M0,0 L9,4.5 L0,9 z" class="arrow-weak" />
            </marker>
            <marker id="biz-arrow-active" markerWidth="9" markerHeight="9" refX="7.5" refY="4.5" orient="auto">
              <path d="M0,0 L9,4.5 L0,9 z" class="arrow-active" />
            </marker>
            <!-- 自定义色箭头：按去重颜色动态生成，与 edgeArrow 的 biz-arrow-c{i} 对应 -->
            <marker v-for="(c, ci) in customArrowColors" :id="`biz-arrow-c${ci}`"
              markerWidth="9" markerHeight="9" refX="7.5" refY="4.5" orient="auto">
              <path d="M0,0 L9,4.5 L0,9 z" :style="{ fill: c }" />
            </marker>
          </defs>
          <!-- 空白背景：点击收起面板 -->
          <rect :width="canvasW" :height="canvasH" fill="transparent" @click="selection = null" />

          <!-- 依赖边：path 渲染（直线/自然曲线），内联样式优先于 class -->
          <g v-for="e in edges" :key="'e' + e.id">
            <template v-if="edgePath(e)">
              <path :d="edgePath(e)!.d" fill="none"
                class="biz-edge" :class="{ weak: e.strength === 'weak', active: isEdgeSelected(e) }"
                :style="edgeVisual(e)" :marker-end="edgeArrow(e)" />
              <path :d="edgePath(e)!.d" fill="none"
                class="edge-flow" :class="{ weak: e.strength === 'weak', active: isEdgeSelected(e) }"
                :style="edgeFlowStyle(e)" />
              <path :d="edgePath(e)!.d" fill="none"
                stroke="transparent" stroke-width="14" class="edge-hit"
                @click.stop="selectEdge(e)" />
            </template>
          </g>

          <!-- 连线中的临时线 -->
          <line v-if="linking" :x1="linking.x1" :y1="linking.y1" :x2="linking.x2" :y2="linking.y2"
            class="biz-edge linking" marker-end="url(#biz-arrow-active)" />

          <!-- 节点 -->
          <g v-for="n in nodes" :key="'n' + n.id" :transform="`translate(${n.pos_x}, ${n.pos_y})`"
            class="biz-node" :class="{ selected: isNodeSelected(n) }"
            @pointerdown="onNodePointerDown(n, $event)">
            <rect :width="NODE_W" :height="NODE_H" rx="0" class="node-box"
              :style="{ stroke: isNodeSelected(n) ? 'var(--c-blue)' : sevColor(n.state.final) }" />
            <circle cx="16" cy="21" r="4.5" :style="{ fill: sevColor(n.state.final) }" />
            <text x="28" y="25" class="node-name">{{ trunc(n.name, 9) }}</text>
            <text v-if="n.state.score != null" :x="NODE_W - 12" y="25" text-anchor="end" class="node-score"
              :style="{ fill: sevTextColor(n.state.final) }">{{ Math.round(n.state.score) }}</text>
            <text x="28" y="46" class="node-sub">{{ nodeSub(n) }}</text>
            <text v-if="rootIds.includes(n.id)" :x="NODE_W - 12" y="46" text-anchor="end" class="node-root">根</text>
            <!-- 连线手柄：四边各一个 -->
            <circle v-for="sd in SIDES" :key="sd" :cx="portLocal(sd).x" :cy="portLocal(sd).y" r="5" class="link-handle"
              @pointerdown.stop="startLink(n, sd, $event)">
              <title>拖到另一节点建立依赖</title>
            </circle>
          </g>
        </svg>
        <el-empty v-if="detail && !nodes.length" :image-size="60" description="空画布：点上方「+ 设备节点 / + 应用节点」添加节点" class="canvas-empty" />
      </div>
    </template>

    <!-- ========== Dify 式侧弹配置面板（画布保留可见，点选即切换内容） ========== -->
    <el-drawer v-model="drawerOpen" :title="drawerTitle" direction="rtl" :size="'min(420px, 94vw)'" :modal="false" class="biz-drawer">
      <!-- 节点配置 -->
      <template v-if="selectedNode">
        <el-form label-width="90px" label-position="left">
          <el-form-item label="节点类型">
            <el-tag size="small" :type="selectedNode.node_type === 'device' ? 'primary' : 'success'">
              {{ selectedNode.node_type === 'device' ? '设备节点' : '应用节点' }}
            </el-tag>
            <span class="drawer-tip">状态：{{ sevText(selectedNode.state.final) }}<template v-if="selectedNode.state.score != null">（{{ Math.round(selectedNode.state.score) }} 分）</template></span>
          </el-form-item>
          <el-form-item label="名称" required>
            <el-input v-model="selectedNode.name" maxlength="200" @input="dirty = true" />
          </el-form-item>

          <!-- 设备节点：主机 + 模板 + 检查项预览 -->
          <template v-if="selectedNode.node_type === 'device'">
            <el-form-item label="主机">
              <el-select v-model="selectedNode.host_id" filterable clearable placeholder="选择 Zabbix 主机" style="width:100%"
                @change="(v: number | null) => onHostChange(selectedNode!, v)">
                <el-option v-for="h in hosts" :key="h.hostid" :label="h.name || h.host" :value="Number(h.hostid)" />
              </el-select>
            </el-form-item>
            <el-form-item label="关联模板">
              <el-select v-model="selectedNode.template_ids" multiple filterable placeholder="业务巡检按此执行" style="width:100%" @change="dirty = true">
                <el-option v-for="t in templates" :key="t.id" :label="t.name" :value="t.id" :disabled="!t.enabled">
                  <span>{{ t.name }}</span>
                  <span v-if="!t.enabled" style="float:right;color:var(--c-text-muted);font-size:12px">已禁用</span>
                </el-option>
              </el-select>
            </el-form-item>
            <el-form-item label="检查项预览">
              <div class="check-preview">
                <template v-if="boundTemplates.length">
                  <div v-for="t in boundTemplates" :key="t.id" class="pv-group">
                    <div class="pv-title">{{ t.name }}</div>
                    <div v-for="(ck, i) in t.checks || []" :key="i" class="pv-row">
                      <el-tag size="small" type="info">{{ typeLabel(ck.type) }}</el-tag>
                      <span class="pv-name">{{ ck.name }}</span>
                      <span v-if="ck.item_key" class="pv-key mono">{{ ck.item_key }}</span>
                    </div>
                    <div v-if="!(t.checks || []).length" class="pv-empty">该模板暂无检查项</div>
                  </div>
                </template>
                <div v-else class="pv-empty">未关联模板</div>
              </div>
            </el-form-item>
          </template>

          <!-- 应用节点：主机 + 监控项多选；旧手填检查项保留为高级兼容区 -->
          <template v-else>
            <el-form-item label="主机" required>
              <el-select v-model="selectedNode.host_id" filterable clearable placeholder="选择 Zabbix 主机" style="width:100%"
                @change="(v: number | null) => onAppHostChange(selectedNode!, v)">
                <el-option v-for="h in hosts" :key="h.hostid" :label="h.name || h.host" :value="Number(h.hostid)" />
              </el-select>
            </el-form-item>
            <el-form-item label="监控项">
              <el-select :model-value="selectedNode.app_items.map(i => i.key_)" multiple filterable
                :loading="appItemsLoading" :disabled="selectedNode.host_id == null"
                :placeholder="selectedNode.host_id == null ? '请先选择主机' : '从主机监控项清单多选'"
                style="width:100%" @change="(keys: string[]) => onAppItemsChange(selectedNode!, keys)">
                <el-option v-for="it in hostItemList(selectedNode.host_id)" :key="it.itemid" :label="`${it.name} (${it.key_})`" :value="it.key_">
                  <span>{{ it.name }}</span>
                  <span class="item-opt-key mono">{{ it.key_ }}</span>
                </el-option>
              </el-select>
            </el-form-item>
            <el-collapse class="advanced-checks">
              <el-collapse-item :title="`高级：手填检查项（兼容旧定义，${(selectedNode.checks || []).length} 项）`">
                <div class="drawer-tip item-links-tip">仅在未选择监控项时按手填检查项判定节点状态</div>
                <div class="app-checks">
                  <div v-for="(ck, i) in selectedNode.checks" :key="i" class="app-check-row">
                    <el-select v-model="ck.type" placeholder="类型" style="width:100%" @change="dirty = true">
                      <el-option v-for="(label, val) in CHECK_TYPES" :key="val" :label="label" :value="val" />
                    </el-select>
                    <el-input v-model="ck.item_key" placeholder="监控项 Key" @input="dirty = true" />
                    <el-input v-model="ck.name" placeholder="显示名称" @input="dirty = true" />
                    <el-button link type="danger" @click="selectedNode!.checks.splice(i, 1); dirty = true">删除</el-button>
                  </div>
                  <el-button size="small" style="width:100%" @click="selectedNode!.checks.push({ type: 'custom_item', item_key: '', name: '' }); dirty = true">
                    + 添加检查项
                  </el-button>
                </div>
              </el-collapse-item>
            </el-collapse>
          </template>

          <el-form-item label="根节点">
            <el-switch :model-value="rootIds.includes(selectedNode.id)"
              @change="(v: boolean) => toggleRoot(selectedNode!.id, v)" />
            <span class="drawer-tip">服务状态取根节点的最严重者</span>
          </el-form-item>
          <el-form-item>
            <el-button type="danger" plain size="small" @click="removeNode(selectedNode!)">删除节点</el-button>
          </el-form-item>
        </el-form>
      </template>

      <!-- 边配置 -->
      <template v-else-if="selectedEdge">
        <el-form label-width="90px" label-position="left">
          <el-form-item label="依赖关系">
            <div class="edge-rel">
              <span class="edge-node">{{ nodeName(selectedEdge.source_id) }}</span>
              <span class="edge-arrow">→ 依赖 →</span>
              <span class="edge-node">{{ nodeName(selectedEdge.target_id) }}</span>
            </div>
            <div class="drawer-tip">被依赖方故障沿边向依赖方传播</div>
          </el-form-item>
          <el-form-item label="依赖强度">
            <el-radio-group v-model="selectedEdge.strength" @change="dirty = true">
              <el-radio value="strong">强依赖（故障必传播）</el-radio>
              <el-radio value="weak">弱依赖（故障降级为告警）</el-radio>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="线条样式">
            <div class="edge-style">
              <div class="edge-style-row">
                <span class="edge-style-label">线型</span>
                <el-radio-group :model-value="selectedEdge.style?.shape || 'line'"
                  @change="(v: unknown) => setEdgeStyle('shape', v)">
                  <el-radio value="line">直线</el-radio>
                  <el-radio value="curve">自然曲线</el-radio>
                </el-radio-group>
              </div>
              <div class="edge-style-row">
                <span class="edge-style-label">虚实</span>
                <el-select :model-value="selectedEdge.style?.dash || 'default'" style="width:170px"
                  @change="(v: unknown) => setEdgeStyle('dash', v)">
                  <el-option value="default" label="跟随语义（弱依赖虚线）" />
                  <el-option value="solid" label="实线" />
                  <el-option value="dashed" label="虚线" />
                  <el-option value="dotted" label="点线" />
                </el-select>
              </div>
              <div class="edge-style-row">
                <span class="edge-style-label">颜色</span>
                <el-color-picker :model-value="selectedEdge.style?.color"
                  @change="(v: unknown) => setEdgeStyle('color', v)" />
                <span class="drawer-tip">空 = 按强度/选中态</span>
              </div>
              <div class="edge-style-row">
                <span class="edge-style-label">粗细</span>
                <el-input-number :model-value="selectedEdge.style?.width" :min="1" :max="6" :step="0.5" :precision="1"
                  style="width:120px" @change="(v: unknown) => setEdgeStyle('width', v)" />
                <span class="drawer-tip">px，空 = 默认</span>
              </div>
            </div>
          </el-form-item>
          <el-form-item label="监控项级关联">
            <div class="item-links">
              <div v-for="(lk, i) in selectedEdge.item_links" :key="i" class="item-link-row">
                <el-select v-model="lk.source_key" filterable allow-create default-first-option placeholder="source 监控项"
                  style="width:100%" @change="dirty = true">
                  <el-option v-for="k in nodeItemKeys(selectedEdge.source_id)" :key="k.key" :label="k.label" :value="k.key" />
                </el-select>
                <span class="edge-arrow">→</span>
                <el-select v-model="lk.target_key" filterable allow-create default-first-option placeholder="target 监控项"
                  style="width:100%" @change="dirty = true">
                  <el-option v-for="k in nodeItemKeys(selectedEdge.target_id)" :key="k.key" :label="k.label" :value="k.key" />
                </el-select>
                <el-button link type="danger" @click="selectedEdge!.item_links.splice(i, 1); dirty = true">删除</el-button>
              </div>
              <el-button size="small" style="width:100%"
                @click="selectedEdge!.item_links.push({ source_key: '', target_key: '' }); dirty = true">
                + 添加关联
              </el-button>
              <div class="drawer-tip item-links-tip">{{ selectedEdge.item_links.length ? '仅关联的监控项之间传播故障；两端 key 需与节点监控项匹配' : '未配置：按节点级整体关联，任一监控项故障即沿边传播' }}</div>
            </div>
          </el-form-item>
          <el-form-item>
            <el-button type="danger" plain size="small" @click="removeEdge(selectedEdge!)">删除边</el-button>
          </el-form-item>
        </el-form>
      </template>

      <!-- 链设置 -->
      <template v-else-if="selection?.kind === 'chain' && detail">
        <el-form label-width="90px" label-position="left">
          <el-form-item label="链名称" required>
            <el-input v-model="detail.name" maxlength="200" @input="dirty = true" />
          </el-form-item>
          <el-form-item label="描述">
            <el-input v-model="detail.description" type="textarea" :rows="2" maxlength="500" @input="dirty = true" />
          </el-form-item>
          <el-form-item label="核心业务">
            <el-switch v-model="detail.critical" @change="dirty = true" />
            <span class="drawer-tip">报告红标、排序优先</span>
          </el-form-item>
          <el-form-item label="展示顺序">
            <el-input-number v-model="detail.sort_order" :min="0" :max="9999" @change="dirty = true" />
          </el-form-item>
          <el-form-item label="根节点">
            <el-select v-model="rootIds" multiple filterable placeholder="服务入口节点（可多选）" style="width:100%" @change="dirty = true">
              <el-option v-for="n in nodes" :key="n.id" :label="n.name" :value="n.id" />
            </el-select>
          </el-form-item>
        </el-form>
      </template>
    </el-drawer>

    <!-- 新建链弹窗 -->
    <el-dialog v-model="createVisible" title="新建业务链" :width="'min(420px, 94vw)'">
      <el-form label-width="90px" label-position="left">
        <el-form-item label="链名称" required>
          <el-input v-model="createForm.name" maxlength="200" placeholder="如：支付服务" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="createForm.description" type="textarea" :rows="2" maxlength="500" />
        </el-form-item>
        <el-form-item label="核心业务">
          <el-switch v-model="createForm.critical" />
        </el-form-item>
        <el-form-item label="展示顺序">
          <el-input-number v-model="createForm.sort_order" :min="0" :max="9999" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="createChain">创建并编辑</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'
import { bizAPI, hostAPI, templateAPI } from '@/api'
import type {
  BizChainListItem, BizChainDetail, BizChainStatus, BizNode, BizEdge, BizEdgeStyle, BizEdgeSide,
  BizSeverity, BizChainSavePayload, BizHostItem, Host, InspectionTemplate,
} from '@/api/types'

const NODE_W = 160
const NODE_H = 64

/** 四边连接点：手柄位置（节点局部坐标）与外法线（曲线控制点/箭头朝向用） */
const SIDES = ['top', 'right', 'bottom', 'left'] as const
type Side = BizEdgeSide
const SIDE_N: Record<Side, [number, number]> = { top: [0, -1], right: [1, 0], bottom: [0, 1], left: [-1, 0] }

function portLocal(sd: Side) {
  if (sd === 'top') return { x: NODE_W / 2, y: 0 }
  if (sd === 'right') return { x: NODE_W, y: NODE_H / 2 }
  if (sd === 'bottom') return { x: NODE_W / 2, y: NODE_H }
  return { x: 0, y: NODE_H / 2 }
}
function portPoint(n: BizNode, sd: Side) {
  const p = portLocal(sd)
  return { x: n.pos_x + p.x, y: n.pos_y + p.y }
}
function isSide(v: unknown): v is Side {
  return v === 'top' || v === 'right' || v === 'bottom' || v === 'left'
}
/** 未显式指定边时的自动选边：取中心偏移主导轴（兼容存量边，随节点拖动自适应） */
function autoSides(s: BizNode, t: BizNode): [Side, Side] {
  const dx = t.pos_x - s.pos_x
  const dy = t.pos_y - s.pos_y
  if (Math.abs(dx) >= Math.abs(dy)) return dx >= 0 ? ['right', 'left'] : ['left', 'right']
  return dy >= 0 ? ['bottom', 'top'] : ['top', 'bottom']
}

const CHECK_TYPES: Record<string, string> = {
  cpu_usage: 'CPU 使用率', cpu_load: 'CPU 负载', memory_usage: '内存使用率',
  disk_usage: '磁盘使用率', disk_io: '磁盘 IO', network_in: '网络入流量',
  network_out: '网络出流量', ping_loss: 'PING 丢包率', system_uptime: '系统运行时间',
  custom_item: '自定义监控项',
}
const SEV_TEXT: Record<BizSeverity, string> = {
  healthy: '健康', warning: '告警', error: '错误', critical: '严重', unknown: '未知',
}

function sevText(s: BizSeverity) { return SEV_TEXT[s] || s }
function sevColor(s: BizSeverity) {
  if (s === 'healthy') return 'var(--c-ok)'
  if (s === 'warning') return 'var(--c-warning)'
  if (s === 'error' || s === 'critical') return 'var(--c-danger)'
  return 'var(--c-text-muted)'
}
/* 文字变体：节点分数文本在 --c-card 底上需 AA（指示点/描边保持亮语义色，OD「黄只用于指示件」） */
function sevTextColor(s: BizSeverity) {
  if (s === 'healthy') return 'var(--c-ok-deep)'
  if (s === 'warning') return 'var(--c-warning-text)'
  if (s === 'error' || s === 'critical') return 'var(--c-danger)'
  return 'var(--c-text-muted)'
}
function typeLabel(t: string) { return CHECK_TYPES[t] || t }
function trunc(s: string, n: number) { return s.length > n ? s.slice(0, n) + '…' : s }

// ==================== 链列表 ====================
const mode = ref<'list' | 'canvas'>('list')
const chains = ref<BizChainListItem[]>([])
const listLoading = ref(false)

async function loadChains() {
  listLoading.value = true
  try { chains.value = await bizAPI.list() } catch { /* 拦截器已提示 */ }
  finally { listLoading.value = false }
}

function blameName(c: BizChainListItem) {
  return c.blame_node_name || `#${c.status.blame_node_id}`
}

const createVisible = ref(false)
const creating = ref(false)
const createForm = ref({ name: '', description: '', critical: false, sort_order: 0 })

function openCreate() {
  createForm.value = { name: '', description: '', critical: false, sort_order: 0 }
  createVisible.value = true
}

async function createChain() {
  if (!createForm.value.name.trim()) { ElMessage.warning('请填写链名称'); return }
  creating.value = true
  try {
    const created = await bizAPI.create({ ...createForm.value, name: createForm.value.name.trim() })
    createVisible.value = false
    ElMessage.success('已创建，开始编辑依赖图')
    await openCanvas(created.id)
  } catch { /* 拦截器已提示 */ }
  finally { creating.value = false }
}

async function removeChain(c: BizChainListItem) {
  try {
    await ElMessageBox.confirm(`删除业务链「${c.name}」？其节点与依赖边将一并删除，不影响设备巡检任务。`, '删除业务链', { type: 'warning' })
  } catch { return /* 取消 */ }
  try {
    await bizAPI.delete(c.id)
    ElMessage.success('已删除')
    await loadChains()
  } catch { /* 拦截器已提示 */ }
}

// ==================== 画布 ====================
const chainId = ref<number | null>(null)
const detail = ref<BizChainDetail | null>(null)
const nodes = ref<BizNode[]>([])
const edges = ref<BizEdge[]>([])
const rootIds = ref<number[]>([])
const chainStatus = ref<BizChainStatus>({ status: 'unknown', score: null, blame_node_id: null, blame_path: [] })
const canvasLoading = ref(false)
const statusLoading = ref(false)
const saving = ref(false)
const dirty = ref(false)
let tempId = -1
let pollTimer: ReturnType<typeof setInterval> | null = null

const hosts = ref<Host[]>([])
const templates = ref<InspectionTemplate[]>([])
let refDataLoaded = false

async function loadRefData() {
  if (refDataLoaded) return
  try {
    const [hs, ts] = await Promise.all([hostAPI.getHosts(), templateAPI.list()])
    hosts.value = hs || []
    templates.value = ts || []
    refDataLoaded = true
  } catch { /* 拦截器已提示 */ }
}

function cloneCanvas(d: BizChainDetail) {
  detail.value = d
  nodes.value = d.nodes.map(n => ({ ...n, template_ids: [...(n.template_ids || [])], checks: (n.checks || []).map(c => ({ ...c })), app_items: (n.app_items || []).map(i => ({ ...i })), state: { ...n.state, blame_path: [...(n.state.blame_path || [])] } }))
  edges.value = d.edges.map(e => ({ ...e, item_links: (e.item_links || []).map(l => ({ ...l })) }))
  rootIds.value = [...(d.root_node_ids || [])]
  chainStatus.value = d.status
  tempId = -1
  dirty.value = false
  selection.value = null
}

let openSeq = 0

function resetCanvas() {
  detail.value = null
  nodes.value = []
  edges.value = []
  rootIds.value = []
  chainStatus.value = { status: 'unknown', score: null, blame_node_id: null, blame_path: [] }
  tempId = -1
  dirty.value = false
  selection.value = null
  statusLoading.value = false
}

async function openCanvas(id: number) {
  const seq = ++openSeq
  stopPoll()
  chainId.value = id
  mode.value = 'canvas'
  canvasLoading.value = true
  resetCanvas()
  try {
    const [, d] = await Promise.all([loadRefData(), bizAPI.get(id)])
    if (seq !== openSeq) return
    cloneCanvas(d)
    pollTimer = setInterval(() => {
      if (mode.value === 'canvas' && !saving.value && !dirty.value) refreshStatus(true)
    }, 30000)
  } catch { /* 拦截器已提示 */
    if (seq === openSeq) {
      mode.value = 'list'
      chainId.value = null
      detail.value = null
      loadChains()
    }
  } finally {
    if (seq === openSeq) canvasLoading.value = false
  }
}

function stopPoll() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
}

async function backToList() {
  if (dirty.value) {
    try {
      await ElMessageBox.confirm('有未保存的修改，离开将丢弃。确定返回？', '未保存', { type: 'warning' })
    } catch { return }
  }
  openSeq++
  stopPoll()
  mode.value = 'list'
  chainId.value = null
  detail.value = null
  resetCanvas()
  loadChains()
}

const canvasW = computed(() => Math.max(1000, ...nodes.value.map(n => n.pos_x + NODE_W + 120)))
const canvasH = computed(() => Math.max(520, ...nodes.value.map(n => n.pos_y + NODE_H + 120)))

const blameNodeName = computed(() => {
  if (chainStatus.value.blame_node_id == null) return ''
  return nodes.value.find(n => n.id === chainStatus.value.blame_node_id)?.name || ''
})

function nodeSub(n: BizNode) {
  if (n.node_type === 'device') return trunc(n.host_name || (n.host_id != null ? `主机 #${n.host_id}` : '未绑定主机'), 11)
  const items = (n.app_items || []).length
  return items ? `${items} 项监控` : `${(n.checks || []).length} 项检查`
}

function nodeName(id: number) {
  return nodes.value.find(n => n.id === id)?.name || `#${id}`
}

// ==================== 选择与抽屉 ====================
const selection = ref<{ kind: 'node' | 'edge' | 'chain'; id: number } | null>(null)
const drawerOpen = computed({
  get: () => selection.value !== null,
  set: (v: boolean) => { if (!v) selection.value = null },
})
const selectedNode = computed(() => selection.value?.kind === 'node' ? nodes.value.find(n => n.id === selection.value!.id) || null : null)
const selectedEdge = computed(() => selection.value?.kind === 'edge' ? edges.value.find(e => e.id === selection.value!.id) || null : null)
const drawerTitle = computed(() => {
  if (selection.value?.kind === 'node') return selectedNode.value?.node_type === 'device' ? '设备节点配置' : '应用节点配置'
  if (selection.value?.kind === 'edge') return '依赖边配置'
  return '链设置'
})
function isNodeSelected(n: BizNode) { return selection.value?.kind === 'node' && selection.value.id === n.id }
function isEdgeSelected(e: BizEdge) { return selection.value?.kind === 'edge' && selection.value.id === e.id }
function selectEdge(e: BizEdge) { selection.value = { kind: 'edge', id: e.id } }

const boundTemplates = computed(() => {
  const n = selectedNode.value
  if (!n || n.node_type !== 'device') return []
  return templates.value.filter(t => (n.template_ids || []).includes(t.id))
})

function onHostChange(n: BizNode, hostId: number | null) {
  const h = hosts.value.find(x => Number(x.hostid) === hostId)
  n.host_name = h ? (h.name || h.host) : ''
  dirty.value = true
}

// ==================== 监控项清单与监控项级关联 ====================
/** 主机监控项清单缓存（应用节点选择器与边关联下拉共用） */
const hostItemsCache = ref<Record<number, BizHostItem[]>>({})
const hostItemsLoading = ref<Record<number, boolean>>({})
const appItemsLoading = computed(() => {
  const n = selectedNode.value
  return n?.node_type === 'application' && n.host_id != null && !!hostItemsLoading.value[n.host_id]
})

async function loadHostItems(hostId: number | null) {
  if (hostId == null || hostItemsCache.value[hostId] || hostItemsLoading.value[hostId]) return
  hostItemsLoading.value[hostId] = true
  try {
    hostItemsCache.value[hostId] = (await bizAPI.hostItems(hostId)) || []
  } catch { /* 拦截器已提示 */ }
  finally { hostItemsLoading.value[hostId] = false }
}

function hostItemList(hostId: number | null): BizHostItem[] {
  return hostId != null ? (hostItemsCache.value[hostId] || []) : []
}

function onAppHostChange(n: BizNode, hostId: number | null) {
  onHostChange(n, hostId)
  n.app_items = []
  loadHostItems(hostId)
}

function onAppItemsChange(n: BizNode, keys: string[]) {
  const list = hostItemList(n.host_id)
  n.app_items = keys.map(k => {
    const it = list.find(x => x.key_ === k)
    return it ? { itemid: it.itemid, key_: it.key_, name: it.name } : (n.app_items.find(x => x.key_ === k) || { itemid: 0, key_: k, name: k })
  })
  dirty.value = true
}

/** 节点可选监控项：应用节点取 app_items（回退旧 checks）；设备节点取绑定模板检查项 key */
function nodeItemKeys(id: number): { key: string; label: string }[] {
  const n = nodes.value.find(x => x.id === id)
  if (!n) return []
  const out: { key: string; label: string }[] = []
  const push = (key: string, name: string) => {
    if (key && !out.some(o => o.key === key)) out.push({ key, label: name && name !== key ? `${name} (${key})` : key })
  }
  if (n.node_type === 'application') {
    if ((n.app_items || []).length) {
      for (const it of n.app_items) push(it.key_, it.name)
    } else {
      for (const c of n.checks || []) push(c.item_key || '', c.name)
    }
  } else {
    for (const t of templates.value.filter(t => (n.template_ids || []).includes(t.id))) {
      for (const c of t.checks || []) push(c.item_key || '', c.name)
    }
  }
  return out
}

/** 打开抽屉时按需拉取监控项清单：应用节点自身主机 + 边两端设备节点主机 */
watch(() => selection.value, sel => {
  if (!sel) return
  if (sel.kind === 'node') {
    const n = nodes.value.find(x => x.id === sel.id)
    if (n?.node_type === 'application') loadHostItems(n.host_id)
  } else if (sel.kind === 'edge') {
    const e = edges.value.find(x => x.id === sel.id)
    if (!e) return
    for (const nid of [e.source_id, e.target_id]) {
      const n = nodes.value.find(x => x.id === nid)
      if (n?.node_type === 'device') loadHostItems(n.host_id)
    }
  }
}, { immediate: true })

function toggleRoot(id: number, on: boolean) {
  if (on && !rootIds.value.includes(id)) rootIds.value.push(id)
  if (!on) rootIds.value = rootIds.value.filter(x => x !== id)
  dirty.value = true
}

// ==================== 节点/边增删 ====================
function addNode(type: 'device' | 'application') {
  const idx = nodes.value.length
  const id = tempId--
  nodes.value.push({
    id, chain_id: chainId.value!, name: type === 'device' ? `设备节点 ${idx + 1}` : `应用节点 ${idx + 1}`,
    node_type: type, host_id: null, host_name: '', template_ids: [], checks: [], app_items: [],
    pos_x: 60 + (idx % 5) * 200, pos_y: 60 + Math.floor(idx / 5) * 120,
    state: { base: 'unknown', final: 'unknown', blame_path: [], score: null },
  })
  dirty.value = true
  selection.value = { kind: 'node', id }
}

function removeNode(n: BizNode) {
  nodes.value = nodes.value.filter(x => x.id !== n.id)
  edges.value = edges.value.filter(e => e.source_id !== n.id && e.target_id !== n.id)
  rootIds.value = rootIds.value.filter(x => x !== n.id)
  selection.value = null
  dirty.value = true
}

function removeEdge(e: BizEdge) {
  edges.value = edges.value.filter(x => x.id !== e.id)
  selection.value = null
  dirty.value = true
}

/** 写入边线条样式：null/undefined/空串/'default' = 删除该项（回退语义默认） */
function setEdgeStyle(key: keyof BizEdgeStyle, val: unknown) {
  const e = selectedEdge.value
  if (!e) return
  const st: Record<string, unknown> = { ...(e.style || {}) }
  if (val == null || val === '' || val === 'default') delete st[key]
  else st[key] = val
  e.style = Object.keys(st).length ? (st as BizEdgeStyle) : null
  dirty.value = true
}

/** Kahn 拓扑环检测（与后端 detect_cycle 同口径）：返回是否有环 */
function hasCycle(extra?: { source_id: number; target_id: number }): boolean {
  const ids = nodes.value.map(n => n.id)
  const indeg = new Map<number, number>(ids.map(i => [i, 0]))
  const adj = new Map<number, number[]>(ids.map(i => [i, []]))
  const all = extra ? [...edges.value, extra] : edges.value
  for (const e of all) {
    if (!indeg.has(e.source_id) || !indeg.has(e.target_id)) continue
    adj.get(e.target_id)!.push(e.source_id)
    indeg.set(e.source_id, indeg.get(e.source_id)! + 1)
  }
  const queue = ids.filter(i => indeg.get(i) === 0)
  let seen = 0
  while (queue.length) {
    const cur = queue.pop()!
    seen++
    for (const nxt of adj.get(cur)!) {
      indeg.set(nxt, indeg.get(nxt)! - 1)
      if (indeg.get(nxt) === 0) queue.push(nxt)
    }
  }
  return seen !== ids.length
}

function tryAddEdge(sourceId: number, targetId: number, sourceSide: Side, targetSide: Side) {
  if (sourceId === targetId) return
  if (edges.value.some(e => e.source_id === sourceId && e.target_id === targetId)) {
    ElMessage.info('该依赖边已存在')
    return
  }
  if (hasCycle({ source_id: sourceId, target_id: targetId })) {
    ElMessage.warning('该连线会形成循环依赖，已阻止')
    return
  }
  const e: BizEdge = {
    id: tempId--, chain_id: chainId.value!, source_id: sourceId, target_id: targetId,
    strength: 'strong', item_links: [], source_side: sourceSide, target_side: targetSide, style: null,
  }
  edges.value.push(e)
  dirty.value = true
  selectEdge(e)
}

// ==================== 画布交互：拖拽 / 连线 ====================
const svgEl = ref<SVGSVGElement | null>(null)
const dragging = ref<{ id: number; startX: number; startY: number; origX: number; origY: number; moved: boolean } | null>(null)
const linking = ref<{ sourceId: number; sourceSide: Side; x1: number; y1: number; x2: number; y2: number } | null>(null)

function svgPoint(ev: PointerEvent) {
  const el = svgEl.value
  if (!el) return { x: 0, y: 0 }
  const r = el.getBoundingClientRect()
  return { x: ev.clientX - r.left, y: ev.clientY - r.top }
}

function onNodePointerDown(n: BizNode, ev: PointerEvent) {
  if (ev.button !== 0) return
  ev.preventDefault()
  dragging.value = { id: n.id, startX: ev.clientX, startY: ev.clientY, origX: n.pos_x, origY: n.pos_y, moved: false }
  window.addEventListener('pointermove', onDragMove)
  window.addEventListener('pointerup', onDragUp)
}

function onDragMove(ev: PointerEvent) {
  const d = dragging.value
  if (!d) return
  const dx = ev.clientX - d.startX
  const dy = ev.clientY - d.startY
  if (Math.abs(dx) > 3 || Math.abs(dy) > 3) d.moved = true
  if (!d.moved) return
  const n = nodes.value.find(x => x.id === d.id)
  if (!n) return
  n.pos_x = Math.max(0, Math.round(d.origX + dx))
  n.pos_y = Math.max(0, Math.round(d.origY + dy))
  dirty.value = true
}

function onDragUp() {
  const d = dragging.value
  window.removeEventListener('pointermove', onDragMove)
  window.removeEventListener('pointerup', onDragUp)
  dragging.value = null
  if (d && !d.moved) selection.value = { kind: 'node', id: d.id }
}

function startLink(n: BizNode, sd: Side, ev: PointerEvent) {
  if (ev.button !== 0) return
  ev.preventDefault()
  const p = svgPoint(ev)
  const port = portPoint(n, sd)
  linking.value = { sourceId: n.id, sourceSide: sd, x1: port.x, y1: port.y, x2: p.x, y2: p.y }
  window.addEventListener('pointermove', onLinkMove)
  window.addEventListener('pointerup', onLinkUp)
}

function onLinkMove(ev: PointerEvent) {
  if (!linking.value) return
  const p = svgPoint(ev)
  linking.value.x2 = p.x
  linking.value.y2 = p.y
}

function onLinkUp(ev: PointerEvent) {
  window.removeEventListener('pointermove', onLinkMove)
  window.removeEventListener('pointerup', onLinkUp)
  const l = linking.value
  linking.value = null
  if (!l) return
  const p = svgPoint(ev)
  const target = nodes.value.find(n => n.id !== l.sourceId
    && p.x >= n.pos_x && p.x <= n.pos_x + NODE_W && p.y >= n.pos_y && p.y <= n.pos_y + NODE_H)
  if (!target) return
  // 目标边 = 落点距目标节点最近的连接点
  let ts: Side = 'left'
  let best = Infinity
  for (const sd of SIDES) {
    const pp = portPoint(target, sd)
    const d2 = (pp.x - p.x) ** 2 + (pp.y - p.y) ** 2
    if (d2 < best) { best = d2; ts = sd }
  }
  tryAddEdge(l.sourceId, target.id, l.sourceSide, ts)
}

/** 边端点：两侧连接点相连（显式保存的边优先，否则按相对位置自动选）；
 * 目标端点沿法线外偏 2px，箭头尖恰好落在节点边框上 */
function edgeEndpoints(e: BizEdge) {
  const s = nodes.value.find(n => n.id === e.source_id)
  const t = nodes.value.find(n => n.id === e.target_id)
  if (!s || !t) return null
  const [aS, aT] = autoSides(s, t)
  const ss = isSide(e.source_side) ? e.source_side : aS
  const ts = isSide(e.target_side) ? e.target_side : aT
  const p1 = portPoint(s, ss)
  const p2 = portPoint(t, ts)
  const [tnx, tny] = SIDE_N[ts]
  return {
    x1: p1.x, y1: p1.y, nx1: SIDE_N[ss][0], ny1: SIDE_N[ss][1],
    x2: p2.x + tnx * 2, y2: p2.y + tny * 2, nx2: tnx, ny2: tny,
  }
}

/** 渲染路径：直线 M..L..，或自然曲线 = 控制点沿两侧外法线外伸的三次贝塞尔 */
function edgePath(e: BizEdge) {
  const ep = edgeEndpoints(e)
  if (!ep) return null
  if (e.style?.shape !== 'curve') return { d: `M ${ep.x1} ${ep.y1} L ${ep.x2} ${ep.y2}` }
  const dist = Math.hypot(ep.x2 - ep.x1, ep.y2 - ep.y1)
  const k = Math.min(140, Math.max(36, dist / 2))
  const c1x = ep.x1 + ep.nx1 * k
  const c1y = ep.y1 + ep.ny1 * k
  const c2x = ep.x2 + ep.nx2 * k
  const c2y = ep.y2 + ep.ny2 * k
  return { d: `M ${ep.x1} ${ep.y1} C ${c1x} ${c1y}, ${c2x} ${c2y}, ${ep.x2} ${ep.y2}` }
}

/** 边内联视觉：选中恒蓝（覆盖自定义色保证可辨）；其余自定义色优先，回退语义默认 */
function edgeVisual(e: BizEdge): Record<string, string> {
  const st = e.style || {}
  const sel = isEdgeSelected(e)
  const weak = e.strength === 'weak'
  const out: Record<string, string> = {
    stroke: sel ? 'var(--c-blue)' : (st.color || (weak ? 'var(--c-text-muted)' : 'var(--c-text-sub)')),
    strokeWidth: String(st.width ?? (sel ? 2.2 : 1.6)),
  }
  let dash: string | null
  if (st.dash === 'solid') dash = null
  else if (st.dash === 'dashed') dash = '6 4'
  else if (st.dash === 'dotted') dash = '0.1 5'
  else dash = weak ? '5 4' : null
  // 内联显式写 none：覆盖 .weak class 的 dasharray，保证「实线」选项对弱依赖也生效
  out.strokeDasharray = dash ?? 'none'
  if (st.dash === 'dotted') out.strokeLinecap = 'round'
  return out
}

/** 边流动动效：沿依赖方向流动的光点，颜色跟随自定义色或主色 */
function edgeFlowStyle(e: BizEdge): Record<string, string> {
  const st = e.style || {}
  return {
    stroke: st.color || 'var(--c-blue)',
    animationDuration: e.strength === 'weak' ? '2.2s' : '1.4s',
  }
}

/** 自定义色箭头 marker：去重索引，与 defs 中 biz-arrow-c{i} 对应 */
const customArrowColors = computed(() =>
  [...new Set(edges.value.map(e => e.style?.color).filter((c): c is string => !!c))])

function edgeArrow(e: BizEdge) {
  if (isEdgeSelected(e)) return 'url(#biz-arrow-active)'
  const c = e.style?.color
  if (c) {
    const i = customArrowColors.value.indexOf(c)
    if (i >= 0) return `url(#biz-arrow-c${i})`
  }
  return e.strength === 'weak' ? 'url(#biz-arrow-weak)' : 'url(#biz-arrow)'
}

// ==================== 保存与状态刷新 ====================
async function save() {
  if (!detail.value || chainId.value == null) return
  if (!detail.value.name.trim()) { ElMessage.warning('请填写链名称'); return }
  if (hasCycle()) { ElMessage.error('依赖关系存在环，请调整连线后再保存'); return }
  for (const n of nodes.value) {
    if (n.node_type === 'application' && n.host_id == null) {
      ElMessage.warning(`应用节点「${n.name}」未选择主机`); return
    }
  }
  for (const e of edges.value) {
    if ((e.item_links || []).some(l => !l.source_key || !l.target_key)) {
      ElMessage.warning('监控项级关联存在未填写的行，请补全或删除'); return
    }
  }
  const payload: BizChainSavePayload = {
    name: detail.value.name.trim(),
    description: detail.value.description,
    critical: detail.value.critical,
    sort_order: detail.value.sort_order,
    root_node_ids: rootIds.value,
    nodes: nodes.value.map(n => ({
      id: n.id,
      name: n.name,
      node_type: n.node_type,
      host_id: n.host_id,
      host_name: n.host_name,
      template_ids: n.node_type === 'device' ? n.template_ids : [],
      checks: n.node_type === 'application' ? n.checks : [],
      app_items: n.node_type === 'application' ? n.app_items : [],
      pos_x: n.pos_x,
      pos_y: n.pos_y,
    })),
    edges: edges.value.map(e => ({
      id: e.id, source_id: e.source_id, target_id: e.target_id, strength: e.strength,
      item_links: e.item_links || [],
      source_side: e.source_side ?? null, target_side: e.target_side ?? null, style: e.style ?? null,
    })),
  }
  const cid = chainId.value
  saving.value = true
  try {
    const res = await bizAPI.save(cid, payload)
    if (chainId.value !== cid) return
    cloneCanvas(res)
    ElMessage.success('已保存')
  } catch { /* 400 环错误等由拦截器展示 detail */ }
  finally { saving.value = false }
}

async function refreshStatus(silent = false) {
  const cid = chainId.value
  if (cid == null) return
  if (!silent) statusLoading.value = true
  try {
    const res = await bizAPI.status(cid)
    if (chainId.value !== cid || mode.value !== 'canvas') return
    chainStatus.value = { status: res.status, score: res.score, blame_node_id: res.blame_node_id, blame_path: res.blame_path }
    for (const n of nodes.value) {
      const st = res.nodes[n.id]
      if (st) n.state = { ...st, blame_path: [...(st.blame_path || [])] }
    }
  } catch { /* 拦截器已提示 */ }
  finally { if (!silent && chainId.value === cid) statusLoading.value = false }
}

onMounted(loadChains)
onBeforeUnmount(() => {
  openSeq++
  stopPoll()
  window.removeEventListener('pointermove', onDragMove)
  window.removeEventListener('pointerup', onDragUp)
  window.removeEventListener('pointermove', onLinkMove)
  window.removeEventListener('pointerup', onLinkUp)
})
</script>

<style scoped>
/* ===== 链列表 ===== */
.chain-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 14px; min-height: 60px; }
.chain-card { cursor: pointer; border: 1px solid var(--c-border); border-radius: 0; position: relative; transition: border-color .15s; }
.chain-card:hover { border-color: var(--c-blue); }
.chain-card-head { display: flex; align-items: center; gap: 8px; }
.chain-name { font-weight: 600; font-size: 16px; line-height: 24px; color: var(--c-heading); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chain-desc { font-size: 12px; color: var(--c-text-muted); margin: 6px 0 10px; min-height: 18px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chain-meta { display: flex; align-items: center; justify-content: space-between; font-size: 12px; color: var(--c-text-sub); }
.chain-nodes { color: var(--c-text-muted); }
.chain-blame { font-size: 12px; color: var(--c-danger); margin-top: 6px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chain-card-ops { position: absolute; top: 10px; right: 10px; opacity: 0; transition: opacity .15s; }
.chain-card:hover .chain-card-ops { opacity: 1; }
.status-chip { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--c-text-sub); }
.status-dot { width: 8px; height: 8px; border-radius: 50%; flex: none; }
.canvas-status { margin-right: 4px; }

/* ===== 画布 ===== */
:deep(.clickable-row) { cursor: pointer; }
.canvas-wrap {
  position: relative;
  border: 1px solid var(--c-border);
  border-radius: 0;
  overflow: auto;
  height: calc(100dvh - 250px);
  min-height: 420px;
  background-color: #F8FAFC;
  background-image:
    radial-gradient(circle at 1px 1px, rgba(100, 116, 139, 0.28) 1px, transparent 1.2px),
    radial-gradient(ellipse 70% 55% at 0% 0%, rgba(37, 99, 235, 0.07), transparent 70%),
    radial-gradient(ellipse 60% 50% at 100% 100%, rgba(124, 58, 237, 0.05), transparent 70%),
    linear-gradient(180deg, #FCFDFF 0%, #F4F7FB 100%);
  background-size: 20px 20px, 100% 100%, 100% 100%, 100% 100%;
  background-attachment: local;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.7), var(--shadow-card);
}
[data-theme="dark"] .canvas-wrap {
  background-color: #12151A;
  background-image:
    radial-gradient(circle at 1px 1px, rgba(148, 163, 184, 0.22) 1px, transparent 1.2px),
    radial-gradient(ellipse 70% 55% at 0% 0%, rgba(59, 130, 246, 0.10), transparent 70%),
    radial-gradient(ellipse 60% 50% at 100% 100%, rgba(139, 92, 246, 0.08), transparent 70%),
    linear-gradient(180deg, #151920 0%, #101318 100%);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.03);
}
.biz-canvas { display: block; }
.canvas-empty { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; pointer-events: none; }
.biz-node { cursor: grab; }
.biz-node:active { cursor: grabbing; }
.node-box { fill: var(--c-card); stroke-width: 1.6; filter: drop-shadow(0 1px 2px rgba(15, 23, 42, 0.08)); }
.biz-node.selected .node-box { stroke-width: 2.4; }
.node-name { font-size: 13px; font-weight: 600; fill: var(--c-text); }
.node-sub { font-size: 12px; fill: var(--c-text-muted); }
.node-score { font-size: 12px; font-weight: 600; }
.node-root { font-size: 12px; font-weight: 600; fill: var(--c-blue-deep); }
.link-handle { fill: var(--c-blue-soft); stroke: var(--c-blue); stroke-width: 1.4; cursor: crosshair; }
.link-handle:hover { fill: var(--c-blue-mid); }
.biz-edge { stroke: var(--c-text-sub); stroke-width: 1.6; }
.biz-edge.weak { stroke: var(--c-text-muted); stroke-dasharray: 5 4; }
.biz-edge.active { stroke: var(--c-blue); stroke-width: 2.2; }
.biz-edge.linking { stroke: var(--c-blue); stroke-dasharray: 4 3; pointer-events: none; }
.edge-hit { cursor: pointer; }
.edge-flow {
  stroke-width: 3.2;
  stroke-linecap: round;
  stroke-dasharray: 0.1 14;
  opacity: 0.9;
  pointer-events: none;
  animation: edge-flow 1.4s linear infinite;
}
.edge-flow.weak { stroke-width: 2.6; opacity: 0.6; }
.edge-flow.active { stroke-width: 3.8; opacity: 1; }
@keyframes edge-flow {
  from { stroke-dashoffset: 14.1; }
  to { stroke-dashoffset: 0; }
}
@media (prefers-reduced-motion: reduce) {
  .edge-flow { animation: none; display: none; }
}
.arrow-head { fill: var(--c-text-sub); }
.arrow-weak { fill: var(--c-text-muted); }
.arrow-active { fill: var(--c-blue); }

/* ===== 抽屉面板 ===== */
.drawer-tip { font-size: 12px; color: var(--c-text-muted); margin-left: 8px; }
.check-preview { width: 100%; max-height: 260px; overflow: auto; background: var(--c-soft-bg); border: 1px dashed var(--c-border); border-radius: 0; padding: 8px 10px; }
.pv-group + .pv-group { margin-top: 10px; }
.pv-title { font-size: 12px; font-weight: 600; color: var(--c-heading); margin-bottom: 4px; }
.pv-row { display: flex; align-items: center; gap: 6px; padding: 2px 0; font-size: 12px; }
.pv-name { color: var(--c-text-sub); }
.pv-key { color: var(--c-text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pv-empty { font-size: 12px; color: var(--c-text-muted); }
.mono { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 12px; }
.app-checks { width: 100%; display: flex; flex-direction: column; gap: 8px; }
.app-check-row { display: grid; grid-template-columns: 1fr; gap: 6px; padding: 8px; border: 1px solid var(--c-border); border-radius: 0; background: var(--c-soft-bg); }
.edge-rel { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.edge-node { font-weight: 600; color: var(--c-heading); background: var(--c-tag-bg); border-radius: 0; padding: 3px 8px; font-size: 13px; }
.edge-arrow { font-size: 12px; color: var(--c-text-muted); }
.item-opt-key { float: right; color: var(--c-text-muted); font-size: 12px; margin-left: 8px; }
.advanced-checks { width: 100%; margin-top: 4px; border-top: none; }
.item-links { width: 100%; display: flex; flex-direction: column; gap: 8px; }
.item-link-row { display: flex; align-items: center; gap: 6px; }
.item-links-tip { margin-left: 0; }
.edge-style { width: 100%; display: flex; flex-direction: column; gap: 8px; }
.edge-style-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.edge-style-label { width: 30px; flex: none; font-size: 12px; color: var(--c-text-sub); }
/* Dify 式：无遮罩侧弹（:modal=false），画布保留可见可交互 */
</style>
