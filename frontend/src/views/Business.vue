<!-- 业务视图（P2）：业务链列表 + SVG 依赖画布 + Dify 式侧弹配置面板
  链 = 节点（主机 + 监控项 + 健康触发器）+ 有向依赖边；状态由后端传播引擎现算，画布按 state.final 着色。
  保存为整体 PUT：新建节点用负数临时 id，边引用同批负 id，后端映射真实 id。 -->
<template>
  <div class="page-container">
    <!-- ========== 链列表视图 ========== -->
    <template v-if="mode === 'list'">
      <PageHeader title="业务视图" desc="以依赖图定义业务服务：节点绑定 Zabbix 主机，选择该主机的监控项作为指标、触发器作为健康状态；支持监控项级依赖关联，故障沿依赖边传播，定位业务短板。">
        <template #actions>
          <el-button type="primary" size="small" @click="openCreate">
            <el-icon><Plus /></el-icon> 新建链
          </el-button>
        </template>
      </PageHeader>

      <el-alert type="info" :closable="false" show-icon style="margin-bottom:12px"
        title="业务链由业务节点与有向依赖边组成：每个节点绑定一台 Zabbix 主机及其监控项、健康触发器，状态由后端传播引擎实时计算，故障沿依赖边传播并定位业务短板。点击链名称进入画布编排。" />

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
        <el-table-column label="操作" width="124" fixed="right">
          <template #default="{ row }">
            <div class="cell-ops" @click.stop>
              <el-button size="small" link type="primary" @click="openCanvas(row.id)"><el-icon><EditPen /></el-icon>进入画布</el-button>
              <el-dropdown trigger="click" @command="(cmd: string) => chainMore(cmd, row)">
                <button type="button" class="more-btn" aria-label="更多操作"><el-icon><MoreFilled /></el-icon></button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="remove" divided>删除业务链</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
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
            <button v-if="chainStatus.blame_path.length > 1" type="button" class="status-locate"
              title="定位故障传播路径（短板）" @click="focusBlamePath">定位</button>
          </span>
          <button v-if="statusError" type="button" class="status-locate status-retry"
            title="重新刷新业务链状态" @click="refreshStatus()">状态刷新失败，重试</button>
          <el-tag v-if="dirty" size="small" type="warning">未保存</el-tag>
          <el-button size="small" @click="addNode()">+ 节点</el-button>
          <el-button size="small" @click="selectChain()">链设置</el-button>
          <el-button size="small" :loading="statusLoading" @click="refreshStatus">刷新状态</el-button>
          <el-button size="small" type="primary" :loading="saving" :disabled="!dirty" @click="save">保存</el-button>
          <el-button size="small" @click="backToList">返回</el-button>
        </template>
      </PageHeader>

      <div v-if="saveConflict" class="canvas-banner conflict" role="alert">
        <span>保存冲突：{{ saveError || '该业务链已被其他用户修改，本地修改尚未保存。' }}</span>
        <div class="canvas-banner-actions">
          <el-button size="small" type="primary" @click="reloadAfterConflict">丢弃本地并刷新</el-button>
          <el-button size="small" @click="saveConflict = false; saveError = ''">继续编辑</el-button>
        </div>
      </div>
      <div v-else-if="saveError" class="canvas-banner error" role="alert">
        <span>{{ saveError }}</span>
        <div class="canvas-banner-actions">
          <el-button size="small" type="primary" @click="save">重试保存</el-button>
          <el-button size="small" @click="saveError = ''">关闭</el-button>
        </div>
      </div>

      <el-alert type="info" :closable="false" show-icon style="margin-bottom:12px"
        title="拖动节点调整布局，拖节点四角手柄缩放；从节点四边圆点拖到另一节点建立依赖（source 依赖 target）；点边可配线型与样式；工具栏可添加注释框/分组框/文本/分隔线（仅画布展示，不参与巡检）；滚轮缩放，拖空白平移，空格+拖动平移；点节点/边/组件在右侧配置，点空白收起面板；Shift 点击加选、Shift 拖空白框选；Ctrl/Cmd+C/V 复制粘贴、Ctrl/Cmd+Z 撤销、Shift+Ctrl/Cmd+Z 重做；选中后 Delete 删除、方向键（Shift 微调）移动、Esc 取消选中。" />

      <div ref="wrapEl" v-loading="canvasLoading" class="canvas-wrap" :class="{ 'has-drawer': selection !== null }"
        @pointerdown.capture="onCanvasPointerDownCapture">
        <svg v-if="detail" ref="svgEl" :width="viewW" :height="viewH" class="biz-canvas"
          role="group" aria-label="业务依赖关系画布"
          :class="{ 'space-pan': spaceDown || panning }" @wheel.prevent="onWheel" @pointerdown="onCanvasPointerDown">
          <defs>
            <pattern id="biz-grid" width="20" height="20" patternUnits="userSpaceOnUse"
              :patternTransform="`translate(${view.tx} ${view.ty}) scale(${view.scale})`">
              <circle cx="1" cy="1" r="1" class="grid-dot" />
            </pattern>
            <marker id="biz-arrow" markerWidth="9" markerHeight="9" refX="7.5" refY="4.5" orient="auto">
              <path d="M0,0 L9,4.5 L0,9 z" class="arrow-head" />
            </marker>
            <marker id="biz-arrow-weak" markerWidth="9" markerHeight="9" refX="7.5" refY="4.5" orient="auto">
              <path d="M0,0 L9,4.5 L0,9 z" class="arrow-weak" />
            </marker>
            <marker id="biz-arrow-active" markerWidth="9" markerHeight="9" refX="7.5" refY="4.5" orient="auto">
              <path d="M0,0 L9,4.5 L0,9 z" class="arrow-active" />
            </marker>
            <marker id="biz-arrow-fault" markerWidth="9" markerHeight="9" refX="7.5" refY="4.5" orient="auto">
              <path d="M0,0 L9,4.5 L0,9 z" class="arrow-fault" />
            </marker>
            <marker id="biz-arrow-invalid" markerWidth="9" markerHeight="9" refX="7.5" refY="4.5" orient="auto">
              <path d="M0,0 L9,4.5 L0,9 z" class="arrow-invalid" />
            </marker>
            <!-- 自定义色箭头：按去重颜色动态生成，与 edgeArrow 的 biz-arrow-c{i} 对应 -->
            <marker v-for="(c, ci) in customArrowColors" :id="`biz-arrow-c${ci}`"
              markerWidth="9" markerHeight="9" refX="7.5" refY="4.5" orient="auto">
              <path d="M0,0 L9,4.5 L0,9 z" :style="{ fill: c }" />
            </marker>
            <!-- 彩虹边：箭头渐变 + 按边端点坐标生成线性渐变（userSpaceOnUse，兼容水平/垂直/折线/弧线） -->
            <linearGradient id="biz-arrow-rainbow-gradient" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop v-for="(s, si) in RAINBOW_STOPS" :key="si" :offset="s.offset" :style="{ stopColor: s.color }" />
            </linearGradient>
            <marker id="biz-arrow-rainbow" markerWidth="9" markerHeight="9" refX="7.5" refY="4.5" orient="auto">
              <path d="M0,0 L9,4.5 L0,9 z" fill="url(#biz-arrow-rainbow-gradient)" />
            </marker>
            <linearGradient v-for="g in rainbowEdgeGradients" :key="g.id" :id="g.id"
              gradientUnits="userSpaceOnUse" :x1="g.x1" :y1="g.y1" :x2="g.x2" :y2="g.y2">
              <stop v-for="(s, si) in RAINBOW_STOPS" :key="si" :offset="s.offset" :style="{ stopColor: s.color }" />
            </linearGradient>
          </defs>
          <!-- 空白背景：点空白收起面板，拖空白平移画布；Shift+拖空白框选 -->
          <rect :width="viewW" :height="viewH" class="canvas-bg" :fill="showGrid ? 'url(#biz-grid)' : 'none'" />

          <g class="canvas-world" :transform="`translate(${view.tx} ${view.ty}) scale(${view.scale})`">
            <!-- 分组框：画布底层装饰，不参与依赖传播 -->
            <g v-for="a in backgroundAnnotations" :key="'ann-bg' + a.id"
              :transform="`translate(${a.x}, ${a.y})`"
              class="biz-annotation annotation-frame" :class="{ selected: isAnnotationSelected(a) }"
              tabindex="0" role="button" :aria-label="annotationLabel(a)" :aria-pressed="isAnnotationSelected(a)"
              @pointerdown.stop="onAnnotationPointerDown(a, $event)"
              @keydown.enter.prevent.stop="selectAnnotation(a)" @keydown.space.prevent.stop="selectAnnotation(a)">
              <title>{{ annotationLabel(a) }}</title>
              <defs>
                <clipPath :id="annotationClipPathId(a)">
                  <rect :width="a.width" :height="a.height" />
                </clipPath>
              </defs>
              <rect :width="a.width" :height="a.height" rx="2" class="annotation-frame-box"
                :style="{ stroke: annotationColorMeta(a).color, fill: annotationColorMeta(a).soft }" />
              <g :clip-path="annotationClipUrl(a)">
                <text v-for="(line, li) in annotationTitleLines(a)" :key="li"
                  :x="annotationTextX(a)" :y="annotationTitleY(a) + li * annotationTitleLineHeight(a)"
                  :text-anchor="annotationTextAnchor(a)" :font-size="a.font_size + 1"
                  class="annotation-title" :style="{ fill: annotationColorMeta(a).color }">{{ line }}</text>
              </g>
            </g>

            <!-- 注释 / 文本 / 分隔线：位于节点和依赖边之下 -->
            <g v-for="a in foregroundAnnotations" :key="'ann-fg' + a.id"
              :transform="`translate(${a.x}, ${a.y})`"
              class="biz-annotation" :class="['annotation-' + a.type, { selected: isAnnotationSelected(a) }]"
              tabindex="0" role="button" :aria-label="annotationLabel(a)" :aria-pressed="isAnnotationSelected(a)"
              @pointerdown.stop="onAnnotationPointerDown(a, $event)"
              @keydown.enter.prevent.stop="selectAnnotation(a)" @keydown.space.prevent.stop="selectAnnotation(a)">
              <title>{{ annotationLabel(a) }}</title>
              <defs v-if="a.type === 'note' || a.type === 'text'">
                <clipPath :id="annotationClipPathId(a)">
                  <rect :width="a.width" :height="a.height" />
                </clipPath>
              </defs>
              <template v-if="a.type === 'note'">
                <rect :width="a.width" :height="a.height" rx="3" class="annotation-note-box"
                  :style="{ stroke: annotationColorMeta(a).color, fill: annotationColorMeta(a).soft }" />
                <rect :width="a.width" height="4" class="annotation-note-accent"
                  :style="{ fill: annotationColorMeta(a).color }" />
                <g :clip-path="annotationClipUrl(a)">
                  <text v-for="(line, li) in annotationTitleLines(a)" :key="'t' + li"
                    :x="annotationTextX(a)" :y="annotationTitleY(a) + li * annotationTitleLineHeight(a)"
                    :text-anchor="annotationTextAnchor(a)" :font-size="a.font_size + 1"
                    class="annotation-title" :style="{ fill: annotationColorMeta(a).color }">{{ line }}</text>
                  <text v-for="(line, li) in annotationBodyLines(a)" :key="'b' + li"
                    :x="annotationTextX(a)" :y="annotationBodyY(a) + li * annotationLineHeight(a)"
                    :text-anchor="annotationTextAnchor(a)" :font-size="a.font_size"
                    class="annotation-body">{{ line }}</text>
                </g>
              </template>
              <template v-else-if="a.type === 'text'">
                <rect :width="a.width" :height="a.height" class="annotation-hit-box" />
                <g :clip-path="annotationClipUrl(a)">
                  <text v-for="(line, li) in annotationBodyLines(a)" :key="'b' + li"
                    :x="annotationTextX(a)" :y="annotationBodyStartY(a) + li * annotationLineHeight(a)"
                    :text-anchor="annotationTextAnchor(a)" :font-size="a.font_size"
                    class="annotation-body annotation-text-body">{{ line }}</text>
                </g>
              </template>
              <template v-else-if="a.type === 'divider'">
                <rect :width="a.width" :height="a.height" class="annotation-hit-box" />
                <line x1="0" :x2="a.width" :y1="a.height / 2" :y2="a.height / 2"
                  class="annotation-divider-line" :style="{ stroke: annotationColorMeta(a).color }" />
              </template>
            </g>

            <!-- 依赖边：path 渲染（直线/自然曲线），内联样式优先于 class -->
            <g v-for="e in edges" :key="'e' + e.id" class="biz-edge-group"
              :class="{ active: isEdgeSelected(e), fault: isFaultPathEdge(e) }"
              tabindex="0" role="button" :aria-label="edgeTitle(e)" :aria-pressed="isEdgeSelected(e)"
              @keydown.enter.prevent.stop="selectEdge(e)" @keydown.space.prevent.stop="selectEdge(e)">
              <template v-if="edgePath(e)">
                <title>{{ edgeTitle(e) }}</title>
                <path :d="edgePath(e)!.d" fill="none"
                  class="biz-edge"
                  :class="{ weak: e.strength === 'weak', active: isEdgeSelected(e), fault: isFaultPathEdge(e), 'dash-flow': showEdgeDashFlow(e) }"
                  :style="edgeVisual(e)" :marker-end="edgeArrow(e)" />
                <path v-if="showEdgeFlow(e)" :d="edgePath(e)!.d" fill="none"
                  class="edge-flow"
                  :class="{ weak: e.strength === 'weak', active: isEdgeSelected(e), fault: isFaultPathEdge(e), rainbow: !!e.style?.rainbow }"
                  :style="edgeFlowStyle(e)" />
                <path :d="edgePath(e)!.d" fill="none" class="edge-hover" />
                <path :d="edgePath(e)!.d" fill="none"
                  stroke="transparent" stroke-width="14" class="edge-hit"
                  @click.stop="selectEdge(e)" />
              </template>
            </g>

            <!-- 连线中的临时线（建边/改接端点共用） -->
            <line v-if="linking" :x1="linking.x1" :y1="linking.y1" :x2="linking.x2" :y2="linking.y2"
              class="biz-edge linking" :class="{ invalid: linkTarget && !linkTarget.valid }"
              :marker-end="linkTarget && !linkTarget.valid ? 'url(#biz-arrow-invalid)' : 'url(#biz-arrow-active)'" />
            <text v-if="linking && linkTarget && !linkTarget.valid" :x="linking.x2 + 12" :y="linking.y2 - 10"
              class="link-reason">{{ linkTarget.reason }}</text>

            <!-- 节点 -->
            <g v-for="n in nodes" :key="'n' + n.id" :transform="`translate(${n.pos_x}, ${n.pos_y})`"
              class="biz-node" :class="{ selected: isNodeSelected(n) }"
              tabindex="0" role="button" :aria-label="nodeTooltip(n)" :aria-pressed="isNodeSelected(n)"
              @pointerdown.stop="onNodePointerDown(n, $event)"
              @keydown.enter.prevent.stop="selectSingleNode(n.id)" @keydown.space.prevent.stop="selectSingleNode(n.id)">
              <title>{{ nodeTooltip(n) }}</title>
              <rect :width="nodeW(n)" :height="nodeH(n)" rx="0" class="node-box"
                :style="nodeBoxStyle(n)" />
              <circle :cx="n.icon ? 11 : 16" :cy="nodeDotY(n)" :r="n.icon ? 3.5 : 4.5"
                class="node-status-dot" :style="{ fill: sevColor(n.state.final) }" />
              <g v-if="n.icon" class="node-icon" :transform="`translate(${NODE_ICON_X}, ${nodeIconY(n)})`">
                <template v-if="presetPathsFor(n.icon).length">
                  <path v-for="(d, i) in presetPathsFor(n.icon)" :key="i" :d="d" />
                </template>
                <image v-else-if="n.icon.startsWith('custom:')" :href="customIconUrl(n.icon)"
                  width="20" height="20" preserveAspectRatio="xMidYMid meet" />
              </g>
              <text :x="nodeTextX(n)" :y="nodeNameY(n)" class="node-name">{{ nodeNameText(n) }}</text>
              <text v-if="n.state.score != null" :x="nodeW(n) - 12" :y="nodeNameY(n)" text-anchor="end" class="node-score"
                :style="{ fill: sevTextColor(n.state.final) }">{{ Math.round(n.state.score) }}</text>
              <text :x="nodeTextX(n)" :y="nodeSubY(n)" class="node-sub">{{ nodeSub(n) }}</text>
              <text v-if="rootIds.includes(n.id)" :x="nodeW(n) - 12" :y="nodeSubY(n)" text-anchor="end" class="node-root">根</text>
              <!-- 连线目标反馈：合法蓝框 / 非法红框 -->
              <rect v-if="isLinkTarget(n)" :width="nodeW(n)" :height="nodeH(n)" rx="0"
                class="node-link-ring" :class="{ invalid: linkTarget && !linkTarget.valid }" />
              <!-- 连线手柄：四边各一个（12px 命中区 + 5px 可视圆点） -->
              <text v-if="isGroupNode(n) && !rootIds.includes(n.id)" :x="nodeW(n) - 12" :y="nodeSubY(n)" text-anchor="end" class="node-group-mark">组</text>
              <g v-for="sd in SIDES" :key="sd" class="link-handle-g"
                @pointerdown.stop="startLink(n, sd, $event)">
                <circle :cx="portLocal(n, sd).x" :cy="portLocal(n, sd).y" r="12" class="link-handle-hit" />
                <circle :cx="portLocal(n, sd).x" :cy="portLocal(n, sd).y" r="5" class="link-handle" />
                <title>拖到另一节点建立依赖</title>
              </g>
              <!-- 选中节点四角缩放 -->
              <g v-if="isNodeSingleSelected(n)" class="node-resize-handles">
                <circle v-for="corner in RESIZE_CORNERS" :key="corner.key"
                  :cx="corner.fx * nodeW(n)" :cy="corner.fy * nodeH(n)" r="6"
                  class="resize-handle node-resize-handle" :style="{ cursor: corner.cursor }"
                  @pointerdown.stop="onNodeResizeDown(n, corner.key, $event)">
                  <title>拖拽调整节点大小（Shift 等比）</title>
                </circle>
              </g>
            </g>

            <!-- 框选矩形（Shift+拖空白） -->
            <rect v-if="marquee" :x="marquee.x" :y="marquee.y" :width="marquee.w" :height="marquee.h"
              class="canvas-marquee" />

            <!-- 选中注释组件的缩放手柄 -->
            <g v-if="selectedAnnotation" class="annotation-selection-overlay">
              <rect :x="selectedAnnotation.x" :y="selectedAnnotation.y"
                :width="selectedAnnotation.width" :height="selectedAnnotation.height"
                class="annotation-selection-ring" />
              <circle v-for="corner in RESIZE_CORNERS" :key="corner.key"
                :cx="selectedAnnotation.x + corner.fx * selectedAnnotation.width"
                :cy="selectedAnnotation.y + corner.fy * selectedAnnotation.height"
                r="6" class="resize-handle annotation-resize-handle" :style="{ cursor: corner.cursor }"
                @pointerdown.stop="onAnnotationResizeDown(selectedAnnotation!, corner.key, $event)">
                <title>拖拽调整组件大小（Shift 等比）</title>
              </circle>
            </g>

            <!-- 选中边的端点手柄：拖动改接依赖端点/边侧 -->
            <g v-if="selectedEdge && selectedEdgeEndpoints" class="edge-endpoints">
              <circle :cx="selectedEdgeEndpoints.sx" :cy="selectedEdgeEndpoints.sy" r="6" class="edge-endpoint"
                @pointerdown.stop="startRewire(selectedEdge, 'source', $event)">
                <title>拖动改接依赖方起点（source）</title>
              </circle>
              <circle :cx="selectedEdgeEndpoints.tx" :cy="selectedEdgeEndpoints.ty" r="6" class="edge-endpoint"
                @pointerdown.stop="startRewire(selectedEdge, 'target', $event)">
                <title>拖动改接被依赖方终点（target）</title>
              </circle>
            </g>
          </g>
        </svg>
        <div v-if="detail" class="canvas-toolbar" role="toolbar" aria-label="画布工具栏" @pointerdown.stop>
          <button type="button" title="按依赖方向分层整理布局" @click="autoLayout">整理布局</button>
          <button type="button" title="显示/隐藏网格" :aria-pressed="showGrid" :class="{ active: showGrid }" @click="toggleGrid">网格</button>
          <button type="button" title="拖拽时吸附到网格" :aria-pressed="snapGrid" :class="{ active: snapGrid }" @click="toggleSnap">吸附</button>
          <button type="button" title="显示/隐藏小地图" :aria-pressed="showMinimap" :class="{ active: showMinimap }" @click="toggleMinimap">小地图</button>
          <span class="toolbar-sep"></span>
          <button type="button" title="添加注释框（仅画布展示）" @click="addAnnotation('note')">+注释</button>
          <button type="button" title="添加分组框（仅画布展示）" @click="addAnnotation('frame')">+分组框</button>
          <button type="button" title="添加文本标签（仅画布展示）" @click="addAnnotation('text')">+文本</button>
          <button type="button" title="添加分隔线（仅画布展示）" @click="addAnnotation('divider')">+分隔线</button>
          <span class="toolbar-sep"></span>
          <button type="button" title="撤销 (Ctrl+Z)" :disabled="!canUndo" @click="undo">撤销</button>
          <button type="button" title="重做 (Ctrl+Shift+Z)" :disabled="!canRedo" @click="redo">重做</button>
          <span class="toolbar-sep"></span>
          <button type="button" title="缩小" aria-label="缩小" @click="zoomBy(0.8)">−</button>
          <span class="zoom-label">{{ Math.round(view.scale * 100) }}%</span>
          <button type="button" title="放大" aria-label="放大" @click="zoomBy(1.25)">+</button>
          <button type="button" title="重置为 100%" @click="resetZoom">100%</button>
          <button type="button" title="适应画布" @click="fitView">适应</button>
        </div>
        <div v-if="detail && (nodes.length || annotations.length) && showMinimap" class="canvas-minimap" aria-label="画布小地图"
          title="点击跳转到对应区域" @pointerdown.stop="onMinimapPointerDown">
          <svg :viewBox="minimapViewBox" preserveAspectRatio="none" aria-hidden="true">
            <rect v-for="a in annotations" :key="'mma' + a.id" :x="a.x" :y="a.y" :width="a.width" :height="a.height"
              class="minimap-annotation" :style="{ fill: annotationColorMeta(a).soft, stroke: annotationColorMeta(a).color }" />
            <rect v-for="n in nodes" :key="'mm' + n.id" :x="n.pos_x" :y="n.pos_y" :width="nodeW(n)" :height="nodeH(n)"
              class="minimap-node" :style="{ fill: sevColor(n.state.final) }" />
            <rect :x="minimapViewport.x" :y="minimapViewport.y" :width="minimapViewport.w" :height="minimapViewport.h"
              class="minimap-viewport" />
          </svg>
        </div>
        <div v-if="detail" class="canvas-legend" aria-label="图例">
          <span class="lg-item"><i class="lg-dot" :style="{ background: 'var(--c-ok)' }"></i>健康</span>
          <span class="lg-item"><i class="lg-dot" :style="{ background: 'var(--c-warning)' }"></i>告警</span>
          <span class="lg-item"><i class="lg-dot" :style="{ background: 'var(--c-danger)' }"></i>错误/严重</span>
          <span class="lg-item"><i class="lg-dot" :style="{ background: 'var(--c-text-muted)' }"></i>未知</span>
          <span class="lg-sep"></span>
          <span class="lg-item"><i class="lg-root">根</i>根节点</span>
          <span class="lg-item"><i class="lg-line strong"></i>强依赖</span>
          <span class="lg-item"><i class="lg-line weak"></i>弱依赖</span>
          <span class="lg-item"><i class="lg-line fault"></i>故障传播路径</span>
        </div>
        <el-empty v-if="detail && !nodes.length && !annotations.length" :image-size="60"
          description="空画布：点上方「+ 节点」添加业务节点，或点工具栏添加注释组件" class="canvas-empty" />
        <div v-if="canvasError && !detail" class="canvas-error-panel" role="alert">
          <el-empty :image-size="60" :description="`加载业务链失败：${canvasError}`">
            <el-button type="primary" @click="retryLoadCanvas">重试</el-button>
            <el-button @click="backToList">返回列表</el-button>
          </el-empty>
        </div>
      </div>
    </template>

    <!-- ========== Dify 式侧弹配置面板（画布保留可见，点选即切换内容） ========== -->
    <el-drawer v-model="drawerOpen" :title="drawerTitle" direction="rtl" :size="'min(420px, 94vw)'" :modal="false"
      :trap-focus="false" class="biz-drawer" :style="drawerStyle">
      <!-- 多选面板：批量对齐/复制/删除 -->
      <template v-if="selection?.kind === 'multi'">
        <div class="multi-summary">
          <div class="multi-count">
            已选择 {{ selectedNodes.length }} 个节点<template v-if="selectedEdges.length">、{{ selectedEdges.length }} 条依赖边</template>
          </div>
          <p class="drawer-tip">Shift 点击加选；Shift 拖空白框选；拖任一选中节点可整体移动。</p>
        </div>
        <el-form label-width="90px" label-position="left">
          <el-form-item v-if="selectedNodes.length >= 2" label="对齐">
            <div class="align-actions">
              <el-button size="small" @click="alignNodes('left')">左对齐</el-button>
              <el-button size="small" @click="alignNodes('top')">顶对齐</el-button>
              <el-button size="small" :disabled="selectedNodes.length < 3" @click="alignNodes('hspace')">水平等距</el-button>
              <el-button size="small" :disabled="selectedNodes.length < 3" @click="alignNodes('vspace')">垂直等距</el-button>
            </div>
          </el-form-item>
          <el-form-item label="操作">
            <div class="align-actions">
              <el-button size="small" @click="copySelection()">复制</el-button>
              <el-button size="small" :disabled="!clipboard" @click="pasteClipboard()">粘贴</el-button>
              <el-button size="small" type="danger" plain @click="deleteSelection()">删除所选</el-button>
            </div>
          </el-form-item>
          <el-form-item label="快捷">
            <span class="drawer-tip">Ctrl+C 复制、Ctrl+V 粘贴、Ctrl+Z 撤销、Shift+Ctrl+Z 重做</span>
          </el-form-item>
        </el-form>
      </template>

      <!-- 节点配置 -->
      <template v-else-if="selectedNode">
        <el-form label-width="90px" label-position="left">
          <el-form-item label="状态">
            <span class="drawer-status">当前：{{ sevText(selectedNode.state.final) }}<template v-if="selectedNode.state.score != null">（{{ Math.round(selectedNode.state.score) }} 分）</template></span>
          </el-form-item>
          <el-form-item label="名称" required>
            <el-input v-model="selectedNode.name" maxlength="200" @input="dirty = true" />
          </el-form-item>
          <el-form-item label="节点框色">
            <div class="node-style">
              <div class="node-style-row">
                <span class="edge-style-label">背景</span>
                <el-color-picker :model-value="selectedNode.style?.fill"
                  @change="(v: unknown) => setNodeStyle('fill', v)" />
                <el-button link size="small" :disabled="!selectedNode.style?.fill"
                  @click="setNodeStyle('fill', null)">恢复背景</el-button>
                <span class="edge-style-label">边框</span>
                <el-color-picker :model-value="selectedNode.style?.stroke"
                  @change="(v: unknown) => setNodeStyle('stroke', v)" />
                <el-button link size="small" :disabled="!selectedNode.style?.stroke"
                  @click="setNodeStyle('stroke', null)">恢复边框</el-button>
              </div>
              <div class="drawer-tip node-style-tip">背景默认卡片色，边框默认按健康状态着色；选中时边框显示蓝色</div>
            </div>
          </el-form-item>
          <el-form-item label="尺寸">
            <div class="size-row">
              <el-input-number :model-value="Math.round(nodeW(selectedNode))" :min="NODE_MIN_W" :max="NODE_MAX_W" :step="10"
                :controls="false" style="width:84px"
                @change="(v: number | undefined) => setNodeSize(selectedNode!, v, nodeH(selectedNode!))" />
              <span class="size-sep">×</span>
              <el-input-number :model-value="Math.round(nodeH(selectedNode))" :min="NODE_MIN_H" :max="NODE_MAX_H" :step="8"
                :controls="false" style="width:84px"
                @change="(v: number | undefined) => setNodeSize(selectedNode!, nodeW(selectedNode!), v)" />
              <el-button size="small" @click="resetNodeSize(selectedNode!)">重置</el-button>
            </div>
            <div class="drawer-tip drawer-hint">也可拖拽选中节点四角缩放；按住 Shift 等比缩放</div>
          </el-form-item>
          <el-form-item label="目标类型">
            <el-radio-group v-model="selectedNode.target_type" @change="onTargetTypeChange(selectedNode!)">
              <el-radio-button value="host">单主机</el-radio-button>
              <el-radio-button value="host_group">主机群组</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item v-if="selectedNode.target_type === 'host_group'" label="主机群组" required>
            <el-select v-model="selectedNode.host_group_id" filterable clearable placeholder="选择 Zabbix 主机群组" style="width:100%"
              @change="(v: number | null) => onGroupNodeGroupChange(selectedNode!, v)">
              <el-option v-for="g in hostGroups" :key="g.groupid" :label="g.name" :value="Number(g.groupid)" />
            </el-select>
            <div v-if="selectedNode.host_group_id == null" class="drawer-tip drawer-hint">群组节点巡检时展开群组内每台主机</div>
          </el-form-item>
          <el-form-item v-if="selectedNode.target_type !== 'host_group'" label="群组筛选">
            <el-select :model-value="nodeHostGroupFilter[selectedNode.id] || []" multiple filterable collapse-tags clearable
              placeholder="按主机群组筛选主机（仅前端筛选）" style="width:100%"
              @change="(v: string[]) => onNodeHostGroupFilterChange(selectedNode!, v)">
              <el-option v-for="g in hostGroups" :key="g.groupid" :label="g.name" :value="String(g.groupid)" />
            </el-select>
            <div class="drawer-tip drawer-hint">仅用于筛选下方主机列表，不随节点保存</div>
          </el-form-item>
          <el-form-item :label="selectedNode.target_type === 'host_group' ? '基准主机' : '主机'" required>
            <el-select v-model="selectedNode.host_id" filterable clearable
              :placeholder="selectedNode.target_type === 'host_group'
                ? (selectedNode.host_group_id == null ? '请先选择主机群组' : '选择基准主机')
                : '选择 Zabbix 主机'"
              :disabled="selectedNode.target_type === 'host_group' && selectedNode.host_group_id == null"
              style="width:100%"
              @change="(v: number | null) => onHostChange(selectedNode!, v)">
              <el-option v-for="h in filteredHostsFor(selectedNode)" :key="h.hostid" :label="h.name || h.host" :value="Number(h.hostid)" />
            </el-select>
            <div v-if="selectedNode.host_id == null" class="drawer-tip drawer-hint">
              {{ selectedNode.target_type === 'host_group' ? '先选择基准主机，再配置监控项与触发器签名' : '先选择主机，再选择该主机的监控项与触发器' }}
            </div>
            <div v-else-if="selectedNode.target_type === 'host_group'" class="drawer-tip drawer-hint">基准主机仅用于选择监控项/触发器并生成跨主机匹配签名</div>
          </el-form-item>
          <el-form-item label="图标">
            <div class="icon-picker">
              <button type="button" class="icon-choice" :class="{ active: !selectedNode.icon }"
                title="无图标" @click="setNodeIcon(selectedNode!, '')">无</button>
              <button v-for="p in ICON_PRESETS" :key="p.key" type="button" class="icon-choice"
                :class="{ active: selectedNode.icon === `preset:${p.key}` }" :title="p.label"
                @click="setNodeIcon(selectedNode!, `preset:${p.key}`)">
                <svg viewBox="0 0 24 24" width="20" height="20" class="icon-svg">
                  <path v-for="(d, i) in p.paths" :key="i" :d="d" />
                </svg>
              </button>
              <span v-for="ic in customIcons" :key="ic.id" class="icon-custom-wrap">
                <button type="button" class="icon-choice" :class="{ active: selectedNode.icon === `custom:${ic.id}` }"
                  :title="ic.name || '自定义图标'" @click="setNodeIcon(selectedNode!, `custom:${ic.id}`)">
                  <img :src="ic.url" :alt="ic.name || '自定义图标'" />
                </button>
                <button type="button" class="icon-del" title="删除自定义图标" @click="removeCustomIcon(ic)">×</button>
              </span>
              <button type="button" class="icon-choice icon-upload" :disabled="iconUploading"
                title="上传自定义图标" @click="triggerIconUpload">{{ iconUploading ? '…' : '+ 上传' }}</button>
              <input ref="iconFileInput" type="file" accept="image/png,image/jpeg,image/gif,image/webp,image/svg+xml"
                class="icon-file-input" @change="onIconFileChange" />
            </div>
            <div class="drawer-tip drawer-hint">自定义图标全局共享，单张 ≤200KB，支持 PNG/JPG/GIF/WebP/SVG</div>
          </el-form-item>
          <el-form-item label="监控项">
            <el-select :model-value="selectedNode.metrics.map(m => m.key_)" multiple filterable
              :loading="hostItemsLoadingFor(selectedNode.host_id)" :disabled="selectedNode.host_id == null"
              :placeholder="selectedNode.host_id == null ? '请先选择主机'
                : (selectedNode.target_type === 'host_group' ? '从基准主机监控项多选（按 key 跨主机匹配）' : '从主机监控项多选作为指标')"
              style="width:100%" @change="(keys: string[]) => onMetricsChange(selectedNode!, keys)">
              <el-option v-for="it in hostItemOptions(selectedNode)" :key="it.key_" :label="it.name || '未命名监控项'" :value="it.key_">
                <span>{{ it.name || '未命名监控项' }}</span>
                <span v-if="it.units" class="item-opt-key">{{ it.units }}</span>
              </el-option>
            </el-select>
            <div v-if="hostItemsErrorFor(selectedNode.host_id)" class="drawer-error">
              <span>监控项清单加载失败</span>
              <el-button link type="primary" size="small" @click="retryHostItems(selectedNode!.host_id)">重试</el-button>
            </div>
            <div class="drawer-tip drawer-hint">已选 {{ selectedNode.metrics.length }} 项，用于节点指标与边级关联</div>
          </el-form-item>
          <el-form-item label="健康触发器">
            <el-select :model-value="selectedTriggerKeys(selectedNode)" multiple filterable
              :loading="hostTriggersLoadingFor(selectedNode.host_id)" :disabled="selectedNode.host_id == null"
              :placeholder="selectedNode.host_id == null ? '请先选择主机'
                : (selectedNode.target_type === 'host_group' ? '选择触发器（按名称+关联监控项 key 签名匹配）' : '选择触发器判定节点健康状态')"
              style="width:100%" @change="(ids: string[]) => onTriggersChange(selectedNode!, ids)">
              <el-option v-for="t in hostTriggerOptions(selectedNode)" :key="triggerOptionKey(selectedNode, t)"
                :label="t.description || '未命名触发器'" :value="triggerOptionKey(selectedNode, t)">
                <span>{{ t.description || '未命名触发器' }}</span>
                <span class="item-opt-meta">
                  <el-tag size="small" :type="priorityTagType(t.priority)">{{ priorityLabel(t.priority) }}</el-tag>
                  <span v-if="t.value === '1'" class="opt-problem">当前问题</span>
                </span>
              </el-option>
            </el-select>
            <div v-if="hostTriggersErrorFor(selectedNode.host_id)" class="drawer-error">
              <span>触发器清单加载失败</span>
              <el-button link type="primary" size="small" @click="retryHostTriggers(selectedNode!.host_id)">重试</el-button>
            </div>
            <div class="drawer-tip drawer-hint">
              {{ selectedNode.target_type === 'host_group'
                ? '群组节点取组内所有主机、所有已选触发器的最严重状态；触发器按名称+关联监控项 key 匹配'
                : '节点健康状态取所选触发器中的最严重状态；未选择时为未知' }}
            </div>
          </el-form-item>

          <el-form-item v-if="nodes.length > 1" label="建立依赖">
            <div class="link-quick">
              <el-select v-model="linkTargetPick" filterable placeholder="选择被依赖节点" style="flex:1">
                <el-option v-for="n in otherNodes(selectedNode)" :key="n.id" :label="n.name" :value="n.id" />
              </el-select>
              <el-button size="small" :disabled="linkTargetPick == null" @click="addDependencyFromDrawer(selectedNode!)">添加依赖</el-button>
            </div>
            <div class="drawer-tip">手柄拖线的键盘替代入口：source（当前节点）依赖所选目标</div>
          </el-form-item>
          <el-form-item label="根节点">
            <el-switch :model-value="rootIds.includes(selectedNode.id)"
              @change="(v: boolean) => toggleRoot(selectedNode!.id, v)" />
            <span class="drawer-tip">服务状态取根节点的最严重者</span>
          </el-form-item>
          <el-form-item label="操作">
            <div class="align-actions">
              <el-button size="small" @click="duplicateNode(selectedNode!)">复制节点</el-button>
              <el-button type="danger" plain size="small" @click="removeNode(selectedNode!)">删除节点</el-button>
            </div>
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
                  <el-radio value="ortho">正交折线</el-radio>
                  <el-radio value="rounded">圆角折线</el-radio>
                  <el-radio value="arc">弧线</el-radio>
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
                  <el-option value="dashdot" label="点划线" />
                </el-select>
              </div>
              <div class="edge-style-row">
                <span class="edge-style-label">颜色</span>
                <el-color-picker :model-value="selectedEdge.style?.color"
                  :disabled="!!selectedEdge.style?.rainbow"
                  @change="(v: unknown) => setEdgeStyle('color', v)" />
                <span class="drawer-tip">空 = 按强度/选中态；彩虹开启时忽略</span>
              </div>
              <div class="edge-style-row">
                <span class="edge-style-label">彩虹</span>
                <el-switch :model-value="!!selectedEdge.style?.rainbow"
                  @change="(v: unknown) => setEdgeStyle('rainbow', v)" />
                <span class="drawer-tip">彩虹渐变；选中/故障路径仍优先语义色</span>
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
              <div class="drawer-tip item-links-tip">{{ selectedEdge.item_links.length ? '仅所选监控项之间传播故障；两端监控项需属于对应节点，否则保存会被拒绝' : '未配置：按节点级整体关联，任一监控项故障即沿边传播' }}</div>
            </div>
          </el-form-item>
          <el-form-item>
            <el-button type="danger" plain size="small" @click="removeEdge(selectedEdge!)">删除边</el-button>
          </el-form-item>
        </el-form>
      </template>

      <!-- 注释 / 装饰组件配置 -->
      <template v-else-if="selectedAnnotation">
        <el-form label-width="90px" label-position="left">
          <el-form-item label="组件类型">
            <el-tag size="small">{{ annotationTypeLabel(selectedAnnotation.type) }}</el-tag>
            <span class="drawer-tip annotation-tip">仅画布展示，不参与依赖传播、巡检与报告</span>
          </el-form-item>
          <el-form-item v-if="selectedAnnotation.type === 'note' || selectedAnnotation.type === 'frame'" label="标题">
            <el-input v-model="selectedAnnotation.title" maxlength="100" placeholder="输入标题" @input="dirty = true" />
          </el-form-item>
          <el-form-item v-if="selectedAnnotation.type === 'note' || selectedAnnotation.type === 'text'" label="文本内容">
            <el-input v-model="selectedAnnotation.text" type="textarea" :rows="4" maxlength="2000"
              placeholder="输入注释或标签文本" @input="dirty = true" />
          </el-form-item>
          <el-form-item label="颜色">
            <div class="annotation-colors">
              <button v-for="c in ANNOTATION_COLORS" :key="c.key" type="button"
                class="annotation-color-btn" :class="{ active: selectedAnnotation.color === c.key }"
                :title="c.label" :style="{ background: c.color }"
                @click="onAnnotationColorChange(selectedAnnotation!, c.key)"></button>
            </div>
          </el-form-item>
          <el-form-item v-if="selectedAnnotation.type !== 'divider'" label="字号">
            <el-input-number v-model="selectedAnnotation.font_size" :min="10" :max="32" :step="1"
              size="small" @change="dirty = true" />
            <span class="drawer-tip">px</span>
          </el-form-item>
          <el-form-item v-if="selectedAnnotation.type === 'note' || selectedAnnotation.type === 'text'" label="对齐">
            <el-radio-group :model-value="selectedAnnotation.align"
              @change="(v: unknown) => setAnnotationAlign(selectedAnnotation!, v as BizAnnotationAlign)">
              <el-radio-button value="left">左对齐</el-radio-button>
              <el-radio-button value="center">居中</el-radio-button>
              <el-radio-button value="right">右对齐</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="尺寸">
            <div class="size-row">
              <el-input-number :model-value="Math.round(selectedAnnotation.width)"
                :min="annotationMinW(selectedAnnotation)" :max="ANNOTATION_MAX_W" :step="10"
                :controls="false" style="width:84px"
                @change="(v: number | undefined) => setAnnotationSize(selectedAnnotation!, v, selectedAnnotation!.height)" />
              <span class="size-sep">×</span>
              <el-input-number :model-value="Math.round(selectedAnnotation.height)"
                :min="annotationMinH(selectedAnnotation)" :max="ANNOTATION_MAX_H" :step="10"
                :controls="false" style="width:84px"
                @change="(v: number | undefined) => setAnnotationSize(selectedAnnotation!, selectedAnnotation!.width, v)" />
            </div>
            <div class="drawer-tip drawer-hint">也可拖拽四角手柄缩放；按住 Shift 等比缩放</div>
          </el-form-item>
          <el-form-item label="操作">
            <div class="align-actions">
              <el-button size="small" @click="copySelection()">复制</el-button>
              <el-button size="small" :disabled="!clipboard" @click="pasteClipboard()">粘贴</el-button>
              <el-button size="small" type="danger" plain @click="removeAnnotation(selectedAnnotation!)">删除组件</el-button>
            </div>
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
import { ref, reactive, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, EditPen, MoreFilled } from '@element-plus/icons-vue'
import { bizAPI, hostAPI } from '@/api'
import type {
  BizChainListItem, BizChainDetail, BizChainStatus, BizNode, BizNodeStyle, BizEdge, BizEdgeStyle, BizEdgeSide,
  BizSeverity, BizChainSavePayload, BizHostItem, BizHostTrigger, BizNodeMetric, BizNodeTrigger,
  BizIcon, BizNodeTargetType, Host, HostGroup,
  BizAnnotation, BizAnnotationType, BizAnnotationColor, BizAnnotationAlign,
} from '@/api/types'

const NODE_W = 160
const NODE_H = 64
const NODE_MIN_W = 80
const NODE_MIN_H = 48
const NODE_MAX_W = 600
const NODE_MAX_H = 320
const NODE_ICON_X = 10
const ANNOTATION_PAD = 10
const ANNOTATION_MAX_W = 1200
const ANNOTATION_MAX_H = 800
const ANNOTATION_COLORS: { key: BizAnnotationColor; label: string; color: string; soft: string }[] = [
  { key: 'blue', label: '蓝色', color: 'var(--c-blue)', soft: 'var(--c-blue-soft)' },
  { key: 'amber', label: '黄色', color: 'var(--c-warning)', soft: 'var(--c-warn-soft)' },
  { key: 'green', label: '绿色', color: 'var(--c-ok)', soft: 'var(--c-ok-soft)' },
  { key: 'gray', label: '灰色', color: 'var(--c-text-muted)', soft: 'var(--c-soft-bg)' },
  { key: 'red', label: '红色', color: 'var(--c-danger)', soft: 'var(--c-danger-soft)' },
  { key: 'purple', label: '紫色', color: 'var(--c-purple)', soft: 'var(--c-purple-soft)' },
]
const ANNOTATION_COLOR_MAP = new Map(ANNOTATION_COLORS.map(c => [c.key, c]))
const ANNOTATION_TYPE_LABELS: Record<BizAnnotationType, string> = {
  note: '注释框', frame: '分组框', text: '文本标签', divider: '分隔线',
}
const ANNOTATION_DEFAULTS: Record<BizAnnotationType, { width: number; height: number; title: string; text: string }> = {
  note: { width: 240, height: 130, title: '注释', text: '' },
  frame: { width: 360, height: 240, title: '分组标题', text: '' },
  text: { width: 200, height: 40, title: '', text: '文本标签' },
  divider: { width: 240, height: 16, title: '', text: '' },
}
const ANNOTATION_MIN_DIM: Record<BizAnnotationType, { width: number; height: number }> = {
  note: { width: 120, height: 60 },
  frame: { width: 160, height: 80 },
  text: { width: 60, height: 24 },
  divider: { width: 40, height: 12 },
}
const RESIZE_CORNERS = [
  { key: 'nw', fx: 0, fy: 0, cursor: 'nwse-resize' },
  { key: 'ne', fx: 1, fy: 0, cursor: 'nesw-resize' },
  { key: 'sw', fx: 0, fy: 1, cursor: 'nesw-resize' },
  { key: 'se', fx: 1, fy: 1, cursor: 'nwse-resize' },
] as const
type ResizeCorner = typeof RESIZE_CORNERS[number]['key']

/** 内置预设图标（24x24 线性 SVG，节点存 preset:<key>） */
const ICON_PRESETS: { key: string; label: string; paths: string[] }[] = [
  { key: 'server', label: '服务器', paths: ['M4 5h16v6H4z', 'M4 13h16v6H4z', 'M8 8h.01', 'M8 16h.01'] },
  { key: 'database', label: '数据库', paths: ['M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z', 'M4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6', 'M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6'] },
  { key: 'cache', label: '缓存', paths: ['M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3z', 'M4 7.5l8 4.5 8-4.5', 'M12 12v9'] },
  { key: 'web', label: 'Web', paths: ['M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z', 'M3 12h18', 'M12 3c2.5 2.5 4 5.6 4 9s-1.5 6.5-4 9c-2.5-2.5-4-5.6-4-9s1.5-6.5 4-9z'] },
  { key: 'api', label: 'API', paths: ['M8 4L3 12l5 8', 'M16 4l5 8-5 8', 'M13.5 5l-3 14'] },
  { key: 'queue', label: '队列', paths: ['M4 5h4v4H4z', 'M10 5h4v4h-4z', 'M16 5h4v4h-4z', 'M4 15h4v4H4z', 'M10 15h4v4h-4z', 'M16 15h4v4h-4z', 'M8 7h2', 'M14 7h2', 'M6 9v6', 'M12 9v6', 'M18 9v6'] },
  { key: 'storage', label: '存储', paths: ['M3 6h18v5H3z', 'M3 13h18v5H3z', 'M6 8.5h.01', 'M6 15.5h.01', 'M12 8.5h5', 'M12 15.5h5'] },
  { key: 'network', label: '网络', paths: ['M12 3a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z', 'M5 16a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z', 'M19 16a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z', 'M12 8v4', 'M12 12L6.5 16', 'M12 12l5.5 4'] },
  { key: 'monitor', label: '监控', paths: ['M3 12h4l2-6 4 12 2-6h6'] },
  { key: 'auth', label: '认证', paths: ['M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6l7-3z', 'M9 12l2 2 4-4'] },
  { key: 'worker', label: '任务', paths: ['M5 8h14v11H5z', 'M9 8V6a3 3 0 0 1 6 0v2', 'M9 12h6', 'M9 15h4'] },
  { key: 'cloud', label: '云', paths: ['M7 18h10a4 4 0 0 0 .5-8 6 6 0 0 0-11.5 1.5A3.5 3.5 0 0 0 7 18z'] },
  { key: 'gateway', label: '网关', paths: ['M4 7h16v10H4z', 'M8 12h8', 'M12 9v6'] },
  { key: 'alert', label: '告警', paths: ['M12 4l9 16H3L12 4z', 'M12 10v4', 'M12 17h.01'] },
]
const ICON_PRESET_MAP = new Map(ICON_PRESETS.map(p => [p.key, p]))
const GRID = 20
const MIN_SCALE = 0.25
const MAX_SCALE = 2.5
const DRAWER_MAX_W = 420
const EDGE_ANIMATION_LIMIT = 200
const HISTORY_LIMIT = 50
const MINIMAP_W = 180
const MINIMAP_H = 110

const route = useRoute()
const router = useRouter()

/** 四边连接点：手柄位置（节点局部坐标）与外法线（曲线控制点/箭头朝向用） */
const SIDES = ['top', 'right', 'bottom', 'left'] as const
type Side = BizEdgeSide
const SIDE_N: Record<Side, [number, number]> = { top: [0, -1], right: [1, 0], bottom: [0, 1], left: [-1, 0] }

function nodeW(n: BizNode) { return n.width || NODE_W }
function nodeH(n: BizNode) { return n.height || NODE_H }
function nodeNameY(n: BizNode) { return Math.max(20, Math.round(nodeH(n) / 2 - 7)) }
function nodeSubY(n: BizNode) { return nodeNameY(n) + 21 }
function nodeIconY(n: BizNode) { return Math.max(6, nodeNameY(n) - 15) }
function nodeDotY(n: BizNode) { return n.icon ? nodeIconY(n) + 2 : nodeNameY(n) - 4 }
function portLocal(n: BizNode, sd: Side) {
  const w = nodeW(n)
  const h = nodeH(n)
  if (sd === 'top') return { x: w / 2, y: 0 }
  if (sd === 'right') return { x: w, y: h / 2 }
  if (sd === 'bottom') return { x: w / 2, y: h }
  return { x: 0, y: h / 2 }
}
function portPoint(n: BizNode, sd: Side) {
  const p = portLocal(n, sd)
  return { x: n.pos_x + p.x, y: n.pos_y + p.y }
}
function isSide(v: unknown): v is Side {
  return v === 'top' || v === 'right' || v === 'bottom' || v === 'left'
}
/** 未显式指定边时的自动选边：取中心偏移主导轴（兼容存量边，随节点拖动自适应） */
function autoSides(s: BizNode, t: BizNode): [Side, Side] {
  const dx = (t.pos_x + nodeW(t) / 2) - (s.pos_x + nodeW(s) / 2)
  const dy = (t.pos_y + nodeH(t) / 2) - (s.pos_y + nodeH(s) / 2)
  if (Math.abs(dx) >= Math.abs(dy)) return dx >= 0 ? ['right', 'left'] : ['left', 'right']
  return dy >= 0 ? ['bottom', 'top'] : ['top', 'bottom']
}

const PRIORITY_TEXT: Record<number, string> = {
  0: '未分类', 1: '信息', 2: '警告', 3: '一般严重', 4: '严重', 5: '灾难',
}
function priorityLabel(p: number) { return PRIORITY_TEXT[p] || '未分类' }
function priorityTagType(p: number): 'info' | 'warning' | 'danger' {
  if (p >= 4) return 'danger'
  if (p >= 2) return 'warning'
  return 'info'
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

/** 文本显示宽度：ASCII 按 1、中文/全角按 2，用于按实际宽度截断节点文本 */
function charUnits(ch: string) {
  const cp = ch.codePointAt(0) || 0
  return cp > 0xff ? 2 : 1
}
function textUnits(s: string) {
  let n = 0
  for (const ch of s) n += charUnits(ch)
  return n
}
function fitWidth(s: string, maxUnits: number) {
  if (maxUnits <= 0) return ''
  if (textUnits(s) <= maxUnits) return s
  let units = 0
  let out = ''
  const limit = maxUnits - charUnits('…')
  for (const ch of s) {
    const w = charUnits(ch)
    if (units + w > limit) break
    units += w
    out += ch
  }
  return out + '…'
}

function wrapUnits(text: string, maxUnits: number, maxLines: number) {
  const source = (text || '').split(/\r?\n/)
  const lines: string[] = []
  for (const para of source) {
    if (!para) { lines.push(''); continue }
    let line = ''
    let units = 0
    for (const ch of para) {
      const w = charUnits(ch)
      if (units + w > maxUnits && line) {
        lines.push(line)
        line = ''
        units = 0
      }
      line += ch
      units += w
    }
    if (line) lines.push(line)
  }
  if (lines.length <= maxLines) return lines
  const out = lines.slice(0, maxLines)
  const last = out[maxLines - 1] || ''
  out[maxLines - 1] = fitWidth(last + '…', maxUnits)
  return out
}

function annotationMinW(a: BizAnnotation) { return ANNOTATION_MIN_DIM[a.type]?.width || 20 }
function annotationMinH(a: BizAnnotation) { return ANNOTATION_MIN_DIM[a.type]?.height || 12 }
function annotationColorMeta(a: BizAnnotation) {
  return ANNOTATION_COLOR_MAP.get(a.color) || ANNOTATION_COLORS[0]
}
function annotationTypeLabel(type: BizAnnotationType) {
  return ANNOTATION_TYPE_LABELS[type] || '注释组件'
}
function annotationUnitBox(a: BizAnnotation) {
  return { minW: annotationMinW(a), minH: annotationMinH(a), maxW: ANNOTATION_MAX_W, maxH: ANNOTATION_MAX_H }
}
function annotationLabel(a: BizAnnotation) {
  const label = annotationTypeLabel(a.type)
  const text = (a.title || a.text || '').trim()
  return text ? `${label}：${text}` : label
}
function annotationClipPathId(a: BizAnnotation) {
  return `biz-ann-clip-${a.id < 0 ? 'tmp' : 'id'}-${Math.abs(a.id)}`
}
function annotationClipUrl(a: BizAnnotation) {
  return `url(#${annotationClipPathId(a)})`
}
function annotationTextUnits(a: BizAnnotation, fontSize: number) {
  const usable = Math.max(20, a.width - ANNOTATION_PAD * 2)
  return Math.max(2, Math.floor(usable / (fontSize * 0.56)))
}
function annotationTitleLines(a: BizAnnotation) {
  if (!a.title) return []
  const font = a.font_size + 1
  const maxLines = a.type === 'frame' ? 1 : 2
  return wrapUnits(a.title, annotationTextUnits(a, font), maxLines)
}
function annotationBodyLines(a: BizAnnotation) {
  if (!a.text) return []
  const font = a.font_size
  const titleCount = annotationTitleLines(a).length
  const lineH = Math.round(font * 1.45)
  const usableH = Math.max(lineH, a.height - ANNOTATION_PAD * 2 - (titleCount ? titleCount * lineH + 6 : 0))
  const maxLines = Math.max(1, Math.floor(usableH / lineH))
  return wrapUnits(a.text, annotationTextUnits(a, font), maxLines)
}
function annotationTitleY(a: BizAnnotation) {
  return ANNOTATION_PAD + a.font_size + 1
}
function annotationTitleLineHeight(a: BizAnnotation) {
  return Math.round((a.font_size + 1) * 1.45) + 1
}
function annotationBodyY(a: BizAnnotation) {
  const titles = annotationTitleLines(a).length
  const lineH = Math.round(a.font_size * 1.45)
  return titles
    ? annotationTitleY(a) + titles * annotationTitleLineHeight(a) + 4
    : annotationTitleY(a) + a.font_size - lineH + 2
}
function annotationLineHeight(a: BizAnnotation) {
  return Math.round(a.font_size * 1.45)
}
function annotationBodyStartY(a: BizAnnotation) {
  return a.type === 'text' ? ANNOTATION_PAD + a.font_size : annotationBodyY(a)
}
function annotationTextAnchor(a: BizAnnotation) {
  if (a.type === 'frame') return 'start'
  return a.align === 'center' ? 'middle' : a.align === 'right' ? 'end' : 'start'
}
function annotationTextX(a: BizAnnotation) {
  if (a.type === 'frame') return ANNOTATION_PAD
  if (a.align === 'center') return a.width / 2
  if (a.align === 'right') return a.width - ANNOTATION_PAD
  return ANNOTATION_PAD
}
/** 通用角点缩放：保持对角点不动，支持网格吸附与 Shift 等比。 */
function resizeBox(orig: { x: number; y: number; width: number; height: number },
  corner: ResizeCorner, dx: number, dy: number,
  minW: number, minH: number, maxW: number, maxH: number,
  snap: boolean, keepAspect: boolean) {
  const snapValue = (v: number) => snap ? Math.round(v / GRID) * GRID : v
  let left = orig.x
  let top = orig.y
  let right = orig.x + orig.width
  let bottom = orig.y + orig.height
  if (corner.includes('e')) right = snapValue(orig.x + orig.width + dx)
  else left = snapValue(orig.x + dx)
  if (corner.includes('s')) bottom = snapValue(orig.y + orig.height + dy)
  else top = snapValue(orig.y + dy)
  left = Math.max(0, left)
  top = Math.max(0, top)
  let width = Math.max(minW, right - left)
  let height = Math.max(minH, bottom - top)
  if (keepAspect && orig.width > 0 && orig.height > 0) {
    const aspect = orig.width / orig.height
    if (width / height > aspect) height = width / aspect
    else width = height * aspect
  }
  width = Math.min(maxW, width)
  height = Math.min(maxH, height)
  if (corner.includes('w')) left = right - width
  else right = left + width
  if (corner.includes('n')) top = bottom - height
  else bottom = top + height
  if (left < 0) { left = 0; width = Math.min(maxW, right - left) }
  if (top < 0) { top = 0; height = Math.min(maxH, bottom - top) }
  return { x: Math.round(left), y: Math.round(top), width: Math.round(width), height: Math.round(height) }
}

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
  return c.blame_node_name || '未知节点'
}

function chainMore(cmd: string, row: BizChainListItem) {
  if (cmd === 'remove') removeChain(row)
}

function confirmDiscard(message = '有未保存的修改，离开将丢弃。确定离开？') {
  if (!dirty.value || mode.value !== 'canvas') return Promise.resolve(true)
  return ElMessageBox.confirm(message, '未保存', { type: 'warning' })
    .then(() => true)
    .catch(() => false)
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
    await ElMessageBox.confirm(`删除业务链「${c.name}」？其节点与依赖边将一并删除，不影响巡检模板与计划。`, '删除业务链', { type: 'warning' })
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
const annotations = ref<BizAnnotation[]>([])
const rootIds = ref<number[]>([])
const chainStatus = ref<BizChainStatus>({ status: 'unknown', score: null, blame_node_id: null, blame_path: [] })
const canvasLoading = ref(false)
const statusLoading = ref(false)
const saving = ref(false)
const dirty = ref(false)
const canvasError = ref('')
const statusError = ref('')
const saveError = ref('')
const saveConflict = ref(false)
let tempId = -1
let annotationTempId = -1
let pollTimer: ReturnType<typeof setInterval> | null = null

const hosts = ref<Host[]>([])
const hostGroups = ref<HostGroup[]>([])
const customIcons = ref<BizIcon[]>([])
const iconUploading = ref(false)
const iconFileInput = ref<HTMLInputElement | null>(null)
/** 单主机节点的前端群组筛选（仅本地 UI 状态，不落库） */
const nodeHostGroupFilter = reactive<Record<number, string[]>>({})
let refDataLoaded = false

async function loadRefData() {
  if (refDataLoaded) return
  try {
    const [hostList, groupList] = await Promise.all([hostAPI.getHosts(), hostAPI.getGroups()])
    hosts.value = Array.isArray(hostList) ? hostList : []
    hostGroups.value = Array.isArray(groupList) ? groupList : []
    refDataLoaded = true
  } catch { /* 拦截器已提示 */ }
}

async function loadCustomIcons() {
  try {
    const list = await bizAPI.icons()
    customIcons.value = Array.isArray(list) ? list : []
  } catch { /* 拦截器已提示 */ }
}

function cloneNode(n: BizNode): BizNode {
  return {
    ...n,
    target_type: n.target_type || 'host',
    host_group_id: n.host_group_id ?? null,
    host_group_name: n.host_group_name || '',
    icon: n.icon || '',
    width: n.width || NODE_W,
    height: n.height || NODE_H,
    style: n.style ? { ...n.style } : (n.style ?? null),
    metrics: (n.metrics || []).map(m => ({ ...m })),
    triggers: (n.triggers || []).map(t => ({
      ...t,
      itemids: [...(t.itemids || [])],
      item_keys: t.item_keys ? [...t.item_keys] : undefined,
    })),
    state: {
      ...(n.state || {}),
      blame_path: [...((n.state || {}).blame_path || [])],
      group_host_count: n.state?.group_host_count ?? null,
      group_abnormal_hosts: [...(n.state?.group_abnormal_hosts || [])],
      group_unknown_hosts: [...(n.state?.group_unknown_hosts || [])],
    },
  }
}

function cloneEdge(e: BizEdge): BizEdge {
  return {
    ...e,
    item_links: (e.item_links || []).map(l => ({ ...l })),
    style: e.style ? { ...e.style } : (e.style ?? null),
  }
}

function cloneAnnotation(a: BizAnnotation): BizAnnotation {
  return {
    id: a.id,
    type: a.type,
    x: a.x || 0,
    y: a.y || 0,
    width: a.width || ANNOTATION_DEFAULTS[a.type]?.width || 200,
    height: a.height || ANNOTATION_DEFAULTS[a.type]?.height || 80,
    title: a.title || '',
    text: a.text || '',
    color: a.color || 'blue',
    font_size: a.font_size || 14,
    align: a.align || 'left',
  }
}

function nextAnnotationTempId() {
  const minId = annotations.value.reduce((m, a) => Math.min(m, a.id), 0)
  annotationTempId = Math.min(annotationTempId, minId - 1, -1)
  return annotationTempId--
}

function cloneCanvas(d: BizChainDetail) {
  detail.value = d
  nodes.value = (d.nodes || []).map(cloneNode)
  edges.value = (d.edges || []).map(cloneEdge)
  annotations.value = (d.annotations || []).map(cloneAnnotation)
  rootIds.value = [...(d.root_node_ids || [])]
  chainStatus.value = d.status
  tempId = -1
  annotationTempId = Math.min(-1, ...annotations.value.map(a => a.id - 1))
  dirty.value = false
  canvasError.value = ''
  statusError.value = ''
  saveError.value = ''
  saveConflict.value = false
  clearSelection()
  resetHistory()
}

let openSeq = 0

function resetCanvas() {
  cancelDrag()
  cancelNodeResize()
  cancelAnnotationDrag()
  cancelLink()
  cancelPan()
  spaceDown.value = false
  detail.value = null
  nodes.value = []
  edges.value = []
  annotations.value = []
  rootIds.value = []
  chainStatus.value = { status: 'unknown', score: null, blame_node_id: null, blame_path: [] }
  tempId = -1
  annotationTempId = -1
  dirty.value = false
  canvasError.value = ''
  statusError.value = ''
  saveError.value = ''
  saveConflict.value = false
  clearSelection()
  resetHistoryEmpty()
  statusLoading.value = false
  view.tx = 0
  view.ty = 0
  view.scale = 1
}

async function openCanvas(id: number, opts: { fromRoute?: boolean } = {}) {
  const seq = ++openSeq
  stopPoll()
  chainId.value = id
  mode.value = 'canvas'
  canvasLoading.value = true
  resetCanvas()
  if (!opts.fromRoute && String(route.params.id ?? '') !== String(id)) {
    void router.push({ name: 'Business', params: { id: String(id) } })
  }
  try {
    const [, , d] = await Promise.all([loadRefData(), loadCustomIcons(), bizAPI.get(id)])
    if (seq !== openSeq) return
    cloneCanvas(d)
    await nextTick()
    if (seq !== openSeq) return
    measureCanvas()
    fitView()
    pollTimer = setInterval(() => {
      if (mode.value === 'canvas' && !saving.value && !dirty.value && !document.hidden) refreshStatus(true)
    }, 30000)
  } catch (err) {
    if (seq === openSeq) canvasError.value = apiErrorInfo(err).detail || '加载业务链失败'
  } finally {
    if (seq === openSeq) canvasLoading.value = false
  }
}

function stopPoll() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
}

async function backToList() {
  if (!(await confirmDiscard('有未保存的修改，离开将丢弃。确定返回？'))) return
  openSeq++
  stopPoll()
  mode.value = 'list'
  chainId.value = null
  detail.value = null
  resetCanvas()
  loadChains()
  if (route.params.id != null && route.params.id !== '') void router.replace({ name: 'Business' })
}

// ==================== 视口（缩放/平移/适应画布） ====================
const wrapEl = ref<HTMLDivElement | null>(null)
const viewW = ref(1000)
const viewH = ref(600)
const view = reactive({ tx: 0, ty: 0, scale: 1 })
const canvasTop = ref(0)
let resizeObs: ResizeObserver | null = null

/** 侧抽屉从画布顶部开始，避免遮住页面标题栏操作按钮与提示条 */
const drawerStyle = computed(() => {
  const top = Math.max(0, canvasTop.value)
  return { top: `${top}px`, bottom: 'auto', height: `calc(100% - ${top}px)` }
})

function measureCanvas() {
  const el = wrapEl.value
  if (!el) return
  viewW.value = Math.max(320, el.clientWidth)
  viewH.value = Math.max(240, el.clientHeight)
  canvasTop.value = Math.max(0, Math.round(el.getBoundingClientRect().top))
}

watch(wrapEl, el => {
  resizeObs?.disconnect()
  resizeObs = null
  if (!el) return
  measureCanvas()
  resizeObs = new ResizeObserver(measureCanvas)
  resizeObs.observe(el)
})

function clampScale(s: number) {
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, s))
}

function zoomAt(sx: number, sy: number, factor: number) {
  const next = clampScale(view.scale * factor)
  if (next === view.scale) return
  const wx = (sx - view.tx) / view.scale
  const wy = (sy - view.ty) / view.scale
  view.tx = sx - wx * next
  view.ty = sy - wy * next
  view.scale = next
}

function onWheel(ev: WheelEvent) {
  if (!detail.value) return
  measureCanvas()
  const rect = svgEl.value?.getBoundingClientRect()
  if (!rect) return
  const sx = ev.clientX - rect.left
  const sy = ev.clientY - rect.top
  zoomAt(sx, sy, Math.exp(-ev.deltaY * 0.0015))
}

function zoomBy(factor: number) {
  zoomAt(viewW.value / 2, viewH.value / 2, factor)
}

function resetZoom() {
  zoomAt(viewW.value / 2, viewH.value / 2, 1 / view.scale)
}

function drawerReserveWidth() {
  if (!selection.value || mode.value !== 'canvas' || !detail.value) return 0
  return Math.min(DRAWER_MAX_W, viewW.value * 0.94)
}

function fitNodes(list: BizNode[], maxScale = 1, extra: { x: number; y: number; width: number; height: number }[] = []) {
  measureCanvas()
  if (!list.length && !extra.length) {
    view.tx = 0
    view.ty = 0
    view.scale = 1
    return
  }
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
  for (const n of list) {
    minX = Math.min(minX, n.pos_x)
    minY = Math.min(minY, n.pos_y)
    maxX = Math.max(maxX, n.pos_x + nodeW(n))
    maxY = Math.max(maxY, n.pos_y + nodeH(n))
  }
  for (const a of extra) {
    minX = Math.min(minX, a.x)
    minY = Math.min(minY, a.y)
    maxX = Math.max(maxX, a.x + a.width)
    maxY = Math.max(maxY, a.y + a.height)
  }
  const pad = 60
  const reserve = drawerReserveWidth()
  const availW = Math.max(pad * 2 + 1, viewW.value - reserve)
  const availH = viewH.value
  const bw = Math.max(1, maxX - minX)
  const bh = Math.max(1, maxY - minY)
  const scale = clampScale(Math.min((availW - pad * 2) / bw, (availH - pad * 2) / bh, maxScale))
  view.scale = scale
  view.tx = pad + (availW - pad * 2 - bw * scale) / 2 - minX * scale
  view.ty = (availH - bh * scale) / 2 - minY * scale
}

function fitView() {
  fitNodes(nodes.value, 1, annotations.value.map(a => ({ x: a.x, y: a.y, width: a.width, height: a.height })))
}

function ensureBoundsVisible(minX: number, minY: number, maxX: number, maxY: number, reserveRight = drawerReserveWidth()) {
  const pad = 48
  const maxRight = Math.max(pad + NODE_W * view.scale, viewW.value - pad - reserveRight)
  const x1 = minX * view.scale + view.tx
  const y1 = minY * view.scale + view.ty
  const x2 = maxX * view.scale + view.tx
  const y2 = maxY * view.scale + view.ty
  if (x1 < pad) view.tx += pad - x1
  else if (x2 > maxRight) view.tx -= x2 - maxRight
  if (y1 < pad) view.ty += pad - y1
  else if (y2 > viewH.value - pad) view.ty -= y2 - (viewH.value - pad)
}

function ensureNodeVisible(n: BizNode, reserveRight = drawerReserveWidth()) {
  ensureBoundsVisible(n.pos_x, n.pos_y, n.pos_x + nodeW(n), n.pos_y + nodeH(n), reserveRight)
}

function ensureAnnotationVisible(a: BizAnnotation, reserveRight = drawerReserveWidth()) {
  ensureBoundsVisible(a.x, a.y, a.x + a.width, a.y + a.height, reserveRight)
}

function ensureSelectionVisible() {
  if (!selection.value || !detail.value || mode.value !== 'canvas') return
  if (selectedAnnotation.value) {
    ensureAnnotationVisible(selectedAnnotation.value)
    return
  }
  const picked = nodes.value.filter(n => selectedNodes.value.includes(n.id))
  if (picked.length === 1) {
    ensureNodeVisible(picked[0])
    return
  }
  if (picked.length > 1) {
    ensureBoundsVisible(
      Math.min(...picked.map(n => n.pos_x)), Math.min(...picked.map(n => n.pos_y)),
      Math.max(...picked.map(n => n.pos_x + nodeW(n))), Math.max(...picked.map(n => n.pos_y + nodeH(n))),
    )
    return
  }
  const e = selectedEdge.value
  if (e) {
    const s = nodes.value.find(n => n.id === e.source_id)
    const t = nodes.value.find(n => n.id === e.target_id)
    if (!s || !t) return
    ensureBoundsVisible(
      Math.min(s.pos_x, t.pos_x), Math.min(s.pos_y, t.pos_y),
      Math.max(s.pos_x + nodeW(s), t.pos_x + nodeW(t)), Math.max(s.pos_y + nodeH(s), t.pos_y + nodeH(t)),
    )
  }
}

function focusBlamePath() {
  const path = chainStatus.value.blame_path || []
  if (!path.length) return
  const wanted = new Set(path)
  const list = nodes.value.filter(n => wanted.has(n.id))
  if (!list.length) return
  fitNodes(list, 1.2)
}

// ==================== 键盘（空格平移 / Esc / Delete / 方向键） ====================
function isTypingTarget(target: EventTarget | null) {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable
}

function isDrawerControlTarget(target: EventTarget | null) {
  if (!(target instanceof HTMLElement)) return false
  if (!target.closest('.biz-drawer')) return false
  return !!target.closest('button, a, input, textarea, select, .el-select, .el-color-picker, .el-input-number, .el-radio-group, .el-switch')
}

/** 画布指针操作前：释放抽屉控件焦点，并把尚未落盘的防抖属性编辑先记为独立历史步骤 */
function onCanvasPointerDownCapture() {
  const active = document.activeElement
  if (active instanceof HTMLElement && active.closest('.biz-drawer')) active.blur()
  flushPendingHistory()
}

async function deleteSelection() {
  if (!detail.value) return
  if (selectedAnnotation.value) {
    removeAnnotation(selectedAnnotation.value)
    return
  }
  const pickedNodes = nodes.value.filter(n => selectedNodes.value.includes(n.id))
  const pickedEdges = edges.value.filter(e => selectedEdges.value.includes(e.id))
  if (!pickedNodes.length && !pickedEdges.length) return
  if (pickedNodes.length === 1 && !pickedEdges.length && !selectedEdges.value.length) {
    const n = pickedNodes[0]
    try {
      await ElMessageBox.confirm(`删除节点「${n.name}」？与其相连的依赖边将一并删除。`, '删除节点', { type: 'warning' })
    } catch { return }
    removeNode(n)
    return
  }
  if (!pickedNodes.length && pickedEdges.length === 1) {
    const e = pickedEdges[0]
    try {
      await ElMessageBox.confirm(`删除依赖边「${nodeName(e.source_id)} → ${nodeName(e.target_id)}」？`, '删除边', { type: 'warning' })
    } catch { return }
    removeEdge(e)
    return
  }
  const nodeIds = new Set(pickedNodes.map(n => n.id))
  const affectedEdges = new Set(pickedEdges.map(e => e.id))
  for (const e of edges.value) {
    if (nodeIds.has(e.source_id) || nodeIds.has(e.target_id)) affectedEdges.add(e.id)
  }
  const parts: string[] = []
  if (pickedNodes.length) parts.push(`${pickedNodes.length} 个节点`)
  if (affectedEdges.size) parts.push(`${affectedEdges.size} 条依赖边`)
  try {
    await ElMessageBox.confirm(`删除选中的 ${parts.join('、')}？与所选节点相连的依赖边将一并删除。`, '批量删除', { type: 'warning' })
  } catch { return }
  nodes.value = nodes.value.filter(n => !nodeIds.has(n.id))
  edges.value = edges.value.filter(e => !affectedEdges.has(e.id))
  rootIds.value = rootIds.value.filter(id => !nodeIds.has(id))
  clearSelection()
  dirty.value = true
  commitHistory()
}

function nudgeSelection(dx: number, dy: number) {
  const a = selectedAnnotation.value
  if (a) {
    a.x = Math.max(0, Math.round(a.x + dx))
    a.y = Math.max(0, Math.round(a.y + dy))
    dirty.value = true
    commitHistory('nudge')
    ensureSelectionVisible()
    return true
  }
  const picked = nodes.value.filter(n => selectedNodes.value.includes(n.id))
  if (!picked.length) return false
  const minX = Math.min(...picked.map(n => n.pos_x))
  const minY = Math.min(...picked.map(n => n.pos_y))
  const ax = Math.max(dx, -minX)
  const ay = Math.max(dy, -minY)
  for (const n of picked) {
    n.pos_x = Math.round(n.pos_x + ax)
    n.pos_y = Math.round(n.pos_y + ay)
  }
  dirty.value = true
  commitHistory('nudge')
  ensureSelectionVisible()
  return true
}

function onKeyDown(ev: KeyboardEvent) {
  if (ev.key === 'Escape' && mode.value === 'canvas') {
    if (marquee.value) cancelMarquee()
    else if (nodeResize.value) cancelNodeResize()
    else if (annotationDrag.value) cancelAnnotationDrag()
    else if (dragging.value) cancelDrag()
    else if (linking.value) cancelLink()
    else if (panning.value) cancelPan()
    else if (selection.value) clearSelection()
    return
  }
  if (isTypingTarget(ev.target) || isDrawerControlTarget(ev.target)) return
  flushPendingHistory()
  const mod = ev.metaKey || ev.ctrlKey
  if (mod && mode.value === 'canvas' && detail.value) {
    const key = ev.key.toLowerCase()
    if (key === 'z') { ev.preventDefault(); if (ev.shiftKey) redo(); else undo(); return }
    if (key === 'y') { ev.preventDefault(); redo(); return }
    if (key === 'c') { if (selectedNodes.value.length || selectedEdges.value.length || selectedAnnotation.value) { ev.preventDefault(); copySelection() } return }
    if (key === 'v') { if (clipboard.value) { ev.preventDefault(); pasteClipboard() } return }
    if (key === 'a') { ev.preventDefault(); selectAllNodes(); return }
  }
  if ((ev.code === 'Space' || ev.key === ' ') && mode.value === 'canvas' && detail.value) {
    spaceDown.value = true
    ev.preventDefault()
    return
  }
  if (mode.value !== 'canvas' || !detail.value || dragging.value || nodeResize.value || annotationDrag.value || linking.value || panning.value || marquee.value) return
  if (ev.key === 'Delete' || ev.key === 'Backspace') {
    if (selection.value) {
      ev.preventDefault()
      void deleteSelection()
    }
    return
  }
  if (selectedNodes.value.length || selectedAnnotation.value) {
    const step = ev.shiftKey ? (snapGrid.value ? GRID / 4 : 1) : (snapGrid.value ? GRID : 5)
    let dx = 0, dy = 0
    if (ev.key === 'ArrowLeft') dx = -step
    else if (ev.key === 'ArrowRight') dx = step
    else if (ev.key === 'ArrowUp') dy = -step
    else if (ev.key === 'ArrowDown') dy = step
    if (dx || dy) {
      if (nudgeSelection(dx, dy)) ev.preventDefault()
    }
  }
}

function onKeyUp(ev: KeyboardEvent) {
  if (ev.code === 'Space' || ev.key === ' ') spaceDown.value = false
}

function onWindowBlur() {
  spaceDown.value = false
  if (marquee.value) cancelMarquee()
  if (nodeResize.value) cancelNodeResize()
  if (annotationDrag.value) cancelAnnotationDrag()
  if (dragging.value) cancelDrag()
  if (linking.value) cancelLink()
  if (panning.value) cancelPan()
}

const blameNodeName = computed(() => {
  if (chainStatus.value.blame_node_id == null) return ''
  return nodes.value.find(n => n.id === chainStatus.value.blame_node_id)?.name || ''
})

function isGroupNode(n: BizNode) {
  return n.target_type === 'host_group'
}

function nodeTextX(n: BizNode) {
  return n.icon ? NODE_ICON_X + 28 : 28
}

function presetPathsFor(icon: string) {
  if (!icon.startsWith('preset:')) return []
  return ICON_PRESET_MAP.get(icon.slice(7))?.paths || []
}

function customIconUrl(icon: string) {
  if (!icon.startsWith('custom:')) return ''
  const id = Number(icon.slice(7))
  return customIcons.value.find(i => i.id === id)?.url || `/api/v1/business/icons/${id}/image`
}

function groupDisplayName(n: BizNode) {
  if (n.host_group_name) return n.host_group_name
  if (n.host_group_id == null) return '未选择主机群组'
  return `主机群组 #${n.host_group_id}`
}

function nodeSubFull(n: BizNode) {
  if (isGroupNode(n)) {
    const count = n.state.group_host_count
    const countTxt = count != null ? `${count} 台主机` : '主机数未知'
    return `${groupDisplayName(n)} · ${countTxt} · ${(n.metrics || []).length} 项指标 · ${(n.triggers || []).length} 个触发器`
  }
  if (n.host_id == null) return '未选择主机'
  const host = hosts.value.find(h => Number(h.hostid) === n.host_id)
  const hostName = n.host_name || host?.name || host?.host || '已选主机'
  return `${hostName} · ${(n.metrics || []).length} 项指标 · ${(n.triggers || []).length} 个触发器`
}

function nodeSub(n: BizNode) {
  const reserve = rootIds.value.includes(n.id) ? 26 : (isGroupNode(n) ? 18 : 0)
  const px = nodeW(n) - nodeTextX(n) - 12 - reserve
  return fitWidth(nodeSubFull(n), Math.max(4, Math.floor(px / 6.2)))
}

function nodeNameText(n: BizNode) {
  const reserve = n.state.score != null ? 38 : 0
  const px = nodeW(n) - nodeTextX(n) - 12 - reserve
  return fitWidth(n.name, Math.max(4, Math.floor(px / 6.5)))
}

function nodeStateLabel(n: BizNode) {
  const score = n.state.score != null ? `（${Math.round(n.state.score)} 分）` : ''
  return `${sevText(n.state.final)}${score}`
}

function nodeTooltip(n: BizNode) {
  if (isGroupNode(n)) {
    const abnormal = (n.state.group_abnormal_hosts || []).join('、') || '无'
    const unknown = (n.state.group_unknown_hosts || []).join('、') || '无'
    const count = n.state.group_host_count != null ? `${n.state.group_host_count} 台` : '未知'
    return `${n.name}\n状态：${nodeStateLabel(n)}\n主机群组：${groupDisplayName(n)}\n主机数量：${count}\n异常主机：${abnormal}\n未知主机：${unknown}\n${(n.metrics || []).length} 项指标 · ${(n.triggers || []).length} 个触发器`
  }
  return `${n.name}\n状态：${nodeStateLabel(n)}\n${nodeSubFull(n)}`
}

function nodeName(id: number) {
  return nodes.value.find(n => n.id === id)?.name || '未知节点'
}

// ==================== 选择与抽屉 ====================
type CanvasSelection = { kind: 'node' | 'edge' | 'chain' | 'annotation'; id: number } | { kind: 'multi' }

const selectedNodes = ref<number[]>([])
const selectedEdges = ref<number[]>([])
const selectedAnnotationId = ref<number | null>(null)
const chainSelected = ref(false)

const selectedAnnotation = computed<BizAnnotation | null>(() => {
  if (selectedAnnotationId.value == null) return null
  return annotations.value.find(a => a.id === selectedAnnotationId.value) || null
})

const selection = computed<CanvasSelection | null>(() => {
  if (chainSelected.value) return { kind: 'chain', id: chainId.value ?? 0 }
  if (selectedAnnotation.value) return { kind: 'annotation', id: selectedAnnotation.value.id }
  if (!selectedNodes.value.length && !selectedEdges.value.length) return null
  if (selectedNodes.value.length === 1 && !selectedEdges.value.length) return { kind: 'node', id: selectedNodes.value[0] }
  if (selectedEdges.value.length === 1 && !selectedNodes.value.length) return { kind: 'edge', id: selectedEdges.value[0] }
  return { kind: 'multi' }
})
const drawerOpen = computed({
  get: () => selection.value !== null,
  set: (v: boolean) => { if (!v) clearSelection() },
})
const selectedNode = computed(() => {
  if (selectedNodes.value.length !== 1 || selectedEdges.value.length || chainSelected.value || selectedAnnotation.value) return null
  return nodes.value.find(n => n.id === selectedNodes.value[0]) || null
})
const selectedEdge = computed(() => {
  if (selectedEdges.value.length !== 1 || selectedNodes.value.length || chainSelected.value || selectedAnnotation.value) return null
  return edges.value.find(e => e.id === selectedEdges.value[0]) || null
})
const backgroundAnnotations = computed(() => annotations.value.filter(a => a.type === 'frame'))
const foregroundAnnotations = computed(() => annotations.value.filter(a => a.type !== 'frame'))
const drawerTitle = computed(() => {
  if (selection.value?.kind === 'multi') return `多选（${selectedNodes.value.length + selectedEdges.value.length} 项）`
  if (selection.value?.kind === 'node') return '节点配置'
  if (selection.value?.kind === 'edge') return '依赖边配置'
  if (selection.value?.kind === 'annotation' && selectedAnnotation.value) {
    return `${annotationTypeLabel(selectedAnnotation.value.type)}设置`
  }
  return '链设置'
})
function isNodeSelected(n: BizNode) { return selectedNodes.value.includes(n.id) }

/** 节点框视觉：选中蓝优先；自定义边框 > 健康状态色；背景自定义 > 卡片默认 */
function nodeBoxStyle(n: BizNode): Record<string, string> {
  const st = n.style || {}
  return {
    fill: st.fill || 'var(--c-card)',
    stroke: isNodeSelected(n) ? 'var(--c-blue)' : (st.stroke || sevColor(n.state.final)),
  }
}
function isNodeSingleSelected(n: BizNode) { return selectedNodes.value.length === 1 && selectedNodes.value[0] === n.id && !selectedAnnotation.value }
function isEdgeSelected(e: BizEdge) { return selectedEdges.value.includes(e.id) }
function isAnnotationSelected(a: BizAnnotation) { return selectedAnnotationId.value === a.id }

function clearSelection() {
  selectedNodes.value = []
  selectedEdges.value = []
  selectedAnnotationId.value = null
  chainSelected.value = false
}

function selectSingleNode(id: number) {
  selectedAnnotationId.value = null
  selectedEdges.value = []
  chainSelected.value = false
  selectedNodes.value = [id]
}

function selectAnnotation(a: BizAnnotation) {
  selectedNodes.value = []
  selectedEdges.value = []
  chainSelected.value = false
  selectedAnnotationId.value = a.id
}

function selectChain() {
  selectedNodes.value = []
  selectedEdges.value = []
  selectedAnnotationId.value = null
  chainSelected.value = true
}

function selectEdge(e: BizEdge) {
  if (selectedEdges.value.includes(e.id) && selectedEdges.value.length === 1 && !selectedNodes.value.length && !selectedAnnotation.value) return
  selectedNodes.value = []
  selectedAnnotationId.value = null
  chainSelected.value = false
  selectedEdges.value = [e.id]
}

function toggleNodeSelection(id: number) {
  chainSelected.value = false
  selectedEdges.value = []
  selectedAnnotationId.value = null
  if (selectedNodes.value.includes(id)) {
    selectedNodes.value = selectedNodes.value.filter(x => x !== id)
  } else {
    selectedNodes.value = [...selectedNodes.value, id]
  }
}

function selectAllNodes() {
  chainSelected.value = false
  selectedEdges.value = []
  selectedAnnotationId.value = null
  selectedNodes.value = nodes.value.map(n => n.id)
}

const linkTargetPick = ref<number | null>(null)
watch(() => selectedNode.value?.id, () => { linkTargetPick.value = null })

function otherNodes(n: BizNode) {
  return nodes.value.filter(x => x.id !== n.id)
}

function addDependencyFromDrawer(n: BizNode) {
  const target = nodes.value.find(x => x.id === linkTargetPick.value)
  if (!target) return
  const [ss, ts] = autoSides(n, target)
  if (tryAddEdge(n.id, target.id, ss, ts)) linkTargetPick.value = null
}

// ==================== 撤销 / 重做（画布快照） ====================
interface CanvasSnapshot {
  nodes: BizNode[]
  edges: BizEdge[]
  annotations: BizAnnotation[]
  rootIds: number[]
  name: string
  description: string
  critical: boolean
  sort_order: number
}

const history = ref<CanvasSnapshot[]>([])
const historyIndex = ref(0)
const canUndo = computed(() => historyIndex.value > 0)
const canRedo = computed(() => historyIndex.value < history.value.length - 1)
let historyTimer: ReturnType<typeof setTimeout> | null = null
let lastHistoryKey = ''
let lastHistoryAt = 0

function takeSnapshot(): CanvasSnapshot {
  return {
    nodes: nodes.value.map(cloneNode),
    edges: edges.value.map(cloneEdge),
    annotations: annotations.value.map(cloneAnnotation),
    rootIds: [...rootIds.value],
    name: detail.value?.name ?? '',
    description: detail.value?.description ?? '',
    critical: detail.value?.critical ?? false,
    sort_order: detail.value?.sort_order ?? 0,
  }
}

function resetHistoryEmpty() {
  if (historyTimer) { clearTimeout(historyTimer); historyTimer = null }
  history.value = []
  historyIndex.value = 0
  lastHistoryKey = ''
  lastHistoryAt = 0
}

function resetHistory() {
  if (historyTimer) { clearTimeout(historyTimer); historyTimer = null }
  history.value = [takeSnapshot()]
  historyIndex.value = 0
  lastHistoryKey = ''
  lastHistoryAt = 0
}

function commitHistory(key = '') {
  if (mode.value !== 'canvas' || !detail.value) return
  if (historyTimer) { clearTimeout(historyTimer); historyTimer = null }
  const snap = takeSnapshot()
  const serialized = JSON.stringify(snap)
  const top = history.value[historyIndex.value]
  if (top && JSON.stringify(top) === serialized) return
  const now = Date.now()
  if (key && key === lastHistoryKey && now - lastHistoryAt < 800 && historyIndex.value === history.value.length - 1) {
    history.value[historyIndex.value] = snap
    lastHistoryAt = now
    return
  }
  const next = history.value.slice(0, historyIndex.value + 1)
  next.push(snap)
  if (next.length > HISTORY_LIMIT) next.shift()
  history.value = next
  historyIndex.value = next.length - 1
  lastHistoryKey = key
  lastHistoryAt = now
}

function scheduleHistoryCommit(key = 'edit') {
  if (mode.value !== 'canvas' || !detail.value) return
  if (historyTimer) clearTimeout(historyTimer)
  historyTimer = setTimeout(() => {
    historyTimer = null
    commitHistory(key)
  }, 350)
}

function flushPendingHistory() {
  if (!historyTimer) return
  clearTimeout(historyTimer)
  historyTimer = null
  commitHistory()
}

function applySnapshot(snap: CanvasSnapshot) {
  nodes.value = snap.nodes.map(cloneNode)
  edges.value = snap.edges.map(cloneEdge)
  annotations.value = snap.annotations.map(cloneAnnotation)
  rootIds.value = [...snap.rootIds]
  if (detail.value) {
    detail.value.name = snap.name
    detail.value.description = snap.description
    detail.value.critical = snap.critical
    detail.value.sort_order = snap.sort_order
  }
  selectedNodes.value = selectedNodes.value.filter(id => nodes.value.some(n => n.id === id))
  selectedEdges.value = selectedEdges.value.filter(id => edges.value.some(e => e.id === id))
  selectedAnnotationId.value = selectedAnnotationId.value != null && annotations.value.some(a => a.id === selectedAnnotationId.value)
    ? selectedAnnotationId.value : null
  chainSelected.value = chainSelected.value && !!detail.value
  dirty.value = true
}

function undo() {
  if (mode.value !== 'canvas' || !detail.value) return
  flushPendingHistory()
  if (!canUndo.value) return
  historyIndex.value--
  lastHistoryKey = ''
  applySnapshot(history.value[historyIndex.value])
}

function redo() {
  if (mode.value !== 'canvas' || !detail.value) return
  if (!canRedo.value) return
  historyIndex.value++
  lastHistoryKey = ''
  applySnapshot(history.value[historyIndex.value])
}

/** 抽屉内属性编辑与零散变更：防抖记录，连续输入合并为一步撤销 */
watch(
  [nodes, edges, annotations, rootIds, () => detail.value?.name, () => detail.value?.description, () => detail.value?.critical, () => detail.value?.sort_order],
  () => {
    if (mode.value !== 'canvas' || !detail.value) return
    if (dragging.value || nodeResize.value || annotationDrag.value || linking.value || panning.value || marquee.value) return
    scheduleHistoryCommit('edit')
  },
  { deep: true },
)

// ==================== 复制 / 粘贴 ====================
const clipboard = ref<{ nodes: BizNode[]; edges: BizEdge[]; annotation?: BizAnnotation } | null>(null)

function copySelection() {
  if (selectedAnnotation.value) {
    clipboard.value = { nodes: [], edges: [], annotation: cloneAnnotation(selectedAnnotation.value) }
    ElMessage.success(`已复制${annotationTypeLabel(selectedAnnotation.value.type)}`)
    return
  }
  const ids = new Set(selectedNodes.value)
  const copiedNodes = nodes.value.filter(n => ids.has(n.id)).map(cloneNode)
  const copiedEdges = copiedNodes.length
    ? edges.value.filter(e => ids.has(e.source_id) && ids.has(e.target_id)).map(cloneEdge)
    : edges.value.filter(e => selectedEdges.value.includes(e.id)).map(cloneEdge)
  if (!copiedNodes.length && !copiedEdges.length) return
  clipboard.value = { nodes: copiedNodes, edges: copiedEdges }
  ElMessage.success(`已复制 ${copiedNodes.length} 个节点${copiedEdges.length ? `、${copiedEdges.length} 条依赖边` : ''}`)
}

function pasteClipboard(offset = 60) {
  const clip = clipboard.value
  if (!clip || !detail.value || chainId.value == null) return
  if (clip.annotation) {
    const a = cloneAnnotation(clip.annotation)
    a.id = nextAnnotationTempId()
    a.x = Math.round(a.x + offset)
    a.y = Math.round(a.y + offset)
    annotations.value.push(a)
    selectAnnotation(a)
    dirty.value = true
    commitHistory()
    ensureSelectionVisible()
    return
  }
  const idMap = new Map<number, number>()
  const newNodes: BizNode[] = clip.nodes.map(src => {
    const id = tempId--
    idMap.set(src.id, id)
    const n = cloneNode(src)
    n.id = id
    n.chain_id = chainId.value!
    n.pos_x = src.pos_x + offset
    n.pos_y = src.pos_y + offset
    if (nodeHostGroupFilter[src.id]?.length) {
      nodeHostGroupFilter[n.id] = [...nodeHostGroupFilter[src.id]]
    }
    return n
  })
  const newEdges: BizEdge[] = []
  const endpointsKnown = (id: number) => idMap.has(id) || nodes.value.some(n => n.id === id) || newNodes.some(n => n.id === id)
  for (const src of clip.edges) {
    const sid = idMap.get(src.source_id) ?? src.source_id
    const tid = idMap.get(src.target_id) ?? src.target_id
    if (sid === tid || !endpointsKnown(sid) || !endpointsKnown(tid)) continue
    if (edges.value.some(e => e.source_id === sid && e.target_id === tid)) continue
    if (newEdges.some(e => e.source_id === sid && e.target_id === tid)) continue
    // 仅复制边（未复制节点）时避免粘出环
    if (!newNodes.length && hasCycle({ source_id: sid, target_id: tid })) continue
    const e = cloneEdge(src)
    e.id = tempId--
    e.chain_id = chainId.value!
    e.source_id = sid
    e.target_id = tid
    newEdges.push(e)
  }
  if (!newNodes.length && !newEdges.length) return
  nodes.value.push(...newNodes)
  edges.value.push(...newEdges)
  chainSelected.value = false
  selectedAnnotationId.value = null
  selectedNodes.value = newNodes.map(n => n.id)
  selectedEdges.value = newNodes.length ? [] : newEdges.map(e => e.id)
  dirty.value = true
  commitHistory()
  ensureSelectionVisible()
}

function filteredHostsFor(n: BizNode): Host[] {
  if (isGroupNode(n)) {
    if (n.host_group_id == null) return []
    return hosts.value.filter(h =>
      (h.groups || []).some(g => Number(g.groupid) === n.host_group_id)
      || Number(h.hostid) === n.host_id)
  }
  const selected = nodeHostGroupFilter[n.id] || []
  if (!selected.length) return hosts.value
  const ids = new Set(selected.map(Number))
  const out = hosts.value.filter(h => (h.groups || []).some(g => ids.has(Number(g.groupid))))
  if (n.host_id != null) {
    const current = hosts.value.find(h => Number(h.hostid) === n.host_id)
    if (current && !out.includes(current)) out.unshift(current)
  }
  return out
}

function onNodeHostGroupFilterChange(n: BizNode, groupIds: string[]) {
  nodeHostGroupFilter[n.id] = [...(groupIds || [])]
  if (n.host_id != null && !filteredHostsFor(n).some(h => Number(h.hostid) === n.host_id)) {
    onHostChange(n, null)
  }
}

function onTargetTypeChange(n: BizNode) {
  n.target_type = (n.target_type || 'host') as BizNodeTargetType
  n.metrics = []
  n.triggers = []
  if (n.target_type === 'host_group') {
    n.host_group_id = n.host_group_id ?? null
    n.host_group_name = n.host_group_name || ''
    if (n.host_group_id != null && n.host_id != null) {
      const h = hosts.value.find(x => Number(x.hostid) === n.host_id)
      if (!h || !(h.groups || []).some(g => Number(g.groupid) === n.host_group_id)) {
        onHostChange(n, null)
      }
    }
  } else {
    n.host_group_id = null
    n.host_group_name = ''
  }
  dirty.value = true
}

function onGroupNodeGroupChange(n: BizNode, groupId: number | null | undefined) {
  const gid = groupId == null ? null : Number(groupId)
  n.host_group_id = gid
  const g = hostGroups.value.find(x => Number(x.groupid) === gid)
  n.host_group_name = g?.name || ''
  if (n.host_id != null) {
    const h = hosts.value.find(x => Number(x.hostid) === n.host_id)
    if (!h || gid == null || !(h.groups || []).some(x => Number(x.groupid) === gid)) {
      onHostChange(n, null)
    }
  }
  dirty.value = true
}

function onHostChange(n: BizNode, hostId: number | null | undefined) {
  const hid = hostId == null ? null : Number(hostId)
  const h = hosts.value.find(x => Number(x.hostid) === hid)
  n.host_id = hid
  n.host_name = h ? (h.name || h.host) : ''
  // 切换主机只更新绑定目标，已配置的监控项/触发器/图标等其它参数全部保留
  dirty.value = true
  if (hid != null) loadHostCatalog(hid)
}

function setNodeIcon(n: BizNode, icon: string) {
  n.icon = icon
  dirty.value = true
}

function triggerIconUpload() {
  iconFileInput.value?.click()
}

async function onIconFileChange(ev: Event) {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || !selectedNode.value) return
  if (file.size > 200 * 1024) { ElMessage.warning('图标文件不能超过 200KB'); return }
  const allowed = ['image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/svg+xml']
  if (!allowed.includes(file.type)) { ElMessage.warning('仅支持 PNG/JPG/GIF/WebP/SVG 图标'); return }
  iconUploading.value = true
  try {
    const ic = await bizAPI.uploadIcon(file, file.name.replace(/\.[^.]+$/, ''))
    if (!customIcons.value.some(x => x.id === ic.id)) customIcons.value.push(ic)
    if (selectedNode.value) setNodeIcon(selectedNode.value, `custom:${ic.id}`)
    ElMessage.success('图标已上传')
  } catch { /* 拦截器已提示 */ } finally { iconUploading.value = false }
}

async function removeCustomIcon(ic: BizIcon) {
  const ref = `custom:${ic.id}`
  if (nodes.value.some(n => n.icon === ref)) {
    ElMessage.warning('图标正在被节点使用，请先更换节点图标')
    return
  }
  try {
    await ElMessageBox.confirm(`删除自定义图标「${ic.name || '未命名'}」？`, '删除图标', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
    })
  } catch { return }
  try {
    await bizAPI.deleteIcon(ic.id)
    customIcons.value = customIcons.value.filter(x => x.id !== ic.id)
    ElMessage.success('图标已删除')
  } catch { /* 拦截器已提示 */ }
}

function duplicateNode(n: BizNode) {
  if (chainId.value == null) return
  const copy = cloneNode(n)
  copy.id = tempId--
  copy.chain_id = chainId.value
  let x = n.pos_x + 60
  let y = n.pos_y + 60
  if (spotOccupied(x, y, nodeW(copy), nodeH(copy))) {
    const spot = findFreeSpot()
    x = spot.x
    y = spot.y
  }
  copy.pos_x = x
  copy.pos_y = y
  if (nodeHostGroupFilter[n.id]?.length) {
    nodeHostGroupFilter[copy.id] = [...nodeHostGroupFilter[n.id]]
  }
  nodes.value.push(copy)
  chainSelected.value = false
  selectedAnnotationId.value = null
  selectedEdges.value = []
  selectedNodes.value = [copy.id]
  dirty.value = true
  commitHistory()
  ensureSelectionVisible()
}

// ==================== 主机监控项 / 触发器清单 ====================
const hostItemsCache = ref<Record<number, BizHostItem[]>>({})
const hostItemsLoading = ref<Record<number, boolean>>({})
const hostItemsError = ref<Record<number, string>>({})
const hostTriggersCache = ref<Record<number, BizHostTrigger[]>>({})
const hostTriggersLoading = ref<Record<number, boolean>>({})
const hostTriggersError = ref<Record<number, string>>({})

async function loadHostItems(hostId: number | null) {
  if (hostId == null || hostItemsCache.value[hostId] || hostItemsLoading.value[hostId]) return
  hostItemsError.value[hostId] = ''
  hostItemsLoading.value[hostId] = true
  try {
    hostItemsCache.value[hostId] = (await bizAPI.hostItems(hostId)) || []
  } catch {
    hostItemsError.value[hostId] = '监控项清单加载失败'
  } finally { hostItemsLoading.value[hostId] = false }
}

async function loadHostTriggers(hostId: number | null) {
  if (hostId == null || hostTriggersCache.value[hostId] || hostTriggersLoading.value[hostId]) return
  hostTriggersError.value[hostId] = ''
  hostTriggersLoading.value[hostId] = true
  try {
    hostTriggersCache.value[hostId] = (await bizAPI.hostTriggers(hostId)) || []
  } catch {
    hostTriggersError.value[hostId] = '触发器清单加载失败'
  } finally { hostTriggersLoading.value[hostId] = false }
}

function loadHostCatalog(hostId: number | null) {
  if (hostId == null) return
  void loadHostItems(hostId)
  void loadHostTriggers(hostId)
}

function retryHostItems(hostId: number | null) { void loadHostItems(hostId) }
function retryHostTriggers(hostId: number | null) { void loadHostTriggers(hostId) }
function hostItemsLoadingFor(hostId: number | null) { return hostId != null && !!hostItemsLoading.value[hostId] }
function hostTriggersLoadingFor(hostId: number | null) { return hostId != null && !!hostTriggersLoading.value[hostId] }
function hostItemsErrorFor(hostId: number | null) { return hostId != null ? (hostItemsError.value[hostId] || '') : '' }
function hostTriggersErrorFor(hostId: number | null) { return hostId != null ? (hostTriggersError.value[hostId] || '') : '' }

function hostItemList(hostId: number | null): BizHostItem[] {
  return hostId != null ? (hostItemsCache.value[hostId] || []) : []
}

function hostTriggerList(hostId: number | null): BizHostTrigger[] {
  return hostId != null ? (hostTriggersCache.value[hostId] || []) : []
}

function hostItemOptions(n: BizNode): BizHostItem[] {
  const out = hostItemList(n.host_id).map(it => ({ ...it }))
  for (const m of n.metrics || []) {
    if (!out.some(x => x.key_ === m.key_)) {
      out.push({ itemid: m.itemid, key_: m.key_, name: m.name || m.key_, units: m.unit || '', lastvalue: '' })
    }
  }
  return out
}

function triggerSignatureOf(t: { description?: string; item_keys?: string[]; signature?: string }) {
  if (t.signature) return t.signature
  const keys = Array.from(new Set((t.item_keys || []).map(k => String(k || '').trim()).filter(Boolean))).sort()
  return JSON.stringify([String(t.description || '').trim(), keys])
}

function triggerOptionKey(n: BizNode, t: BizNodeTrigger) {
  return isGroupNode(n) ? triggerSignatureOf(t) : t.triggerid
}

function selectedTriggerKeys(n: BizNode) {
  return (n.triggers || []).map(t => triggerOptionKey(n, t))
}

function hostTriggerOptions(n: BizNode): (BizNodeTrigger & { value?: string })[] {
  const out: (BizNodeTrigger & { value?: string })[] = []
  const seen = new Set<string>()
  const add = (t: BizNodeTrigger & { value?: string }) => {
    const key = triggerOptionKey(n, t)
    if (seen.has(key)) return
    seen.add(key)
    out.push(t)
  }
  for (const t of hostTriggerList(n.host_id)) {
    add({
      triggerid: t.triggerid,
      description: t.description,
      priority: t.priority,
      itemids: [...(t.itemids || [])],
      item_keys: [...(t.item_keys || [])],
      signature: triggerSignatureOf(t),
      value: t.value,
    })
  }
  for (const t of n.triggers || []) {
    add({
      ...t,
      itemids: [...(t.itemids || [])],
      item_keys: [...(t.item_keys || [])],
      signature: triggerSignatureOf(t),
    })
  }
  return out
}

function onMetricsChange(n: BizNode, keys: string[]) {
  const list = hostItemList(n.host_id)
  const picked: BizNodeMetric[] = []
  for (const key of keys) {
    const it = list.find(x => x.key_ === key)
    if (it) {
      picked.push({ itemid: it.itemid, key_: it.key_, name: it.name || it.key_, unit: it.units || '' })
      continue
    }
    const old = (n.metrics || []).find(x => x.key_ === key)
    if (old) picked.push({ ...old })
  }
  n.metrics = picked
  dirty.value = true
}

function onTriggersChange(n: BizNode, ids: string[]) {
  const group = isGroupNode(n)
  const list = hostTriggerOptions(n)
  const picked: BizNodeTrigger[] = []
  for (const id of ids) {
    const t = list.find(x => triggerOptionKey(n, x) === id)
    if (t) {
      picked.push(group
        ? {
            triggerid: t.triggerid, description: t.description, priority: t.priority,
            itemids: [], item_keys: [...(t.item_keys || [])], signature: triggerSignatureOf(t),
          }
        : {
            triggerid: t.triggerid, description: t.description, priority: t.priority,
            itemids: [...(t.itemids || [])],
          })
      continue
    }
    const old = (n.triggers || []).find(x => triggerOptionKey(n, x) === id)
    if (old) {
      picked.push(group
        ? {
            ...old, itemids: [], item_keys: [...(old.item_keys || [])],
            signature: triggerSignatureOf(old),
          }
        : { ...old, itemids: [...(old.itemids || [])] })
    }
  }
  n.triggers = picked
  dirty.value = true
}

/** 节点可选监控项：来自节点已选指标（边级关联下拉共用） */
function nodeItemKeys(id: number): { key: string; label: string }[] {
  const n = nodes.value.find(x => x.id === id)
  if (!n) return []
  const out: { key: string; label: string }[] = []
  for (const it of n.metrics || []) {
    const key = (it.key_ || '').trim()
    if (!key || out.some(o => o.key === key)) continue
    out.push({ key, label: it.name || '未命名监控项' })
  }
  return out
}

/** 打开抽屉时按需拉取主机清单；选中切换后确保目标不被右侧抽屉遮挡 */
watch(() => selection.value, sel => {
  if (!sel || sel.kind === 'chain' || sel.kind === 'multi') return
  if (sel.kind === 'node') {
    const n = nodes.value.find(x => x.id === sel.id)
    if (n?.host_id != null) loadHostCatalog(n.host_id)
  }
  nextTick(() => {
    if (mode.value !== 'canvas' || dragging.value || linking.value || panning.value || marquee.value) return
    ensureSelectionVisible()
  })
}, { immediate: true })

watch(() => selectedNode.value?.host_id, hid => {
  if (hid != null) loadHostCatalog(hid)
})

function toggleRoot(id: number, on: boolean) {
  if (on && !rootIds.value.includes(id)) rootIds.value.push(id)
  if (!on) rootIds.value = rootIds.value.filter(x => x !== id)
  dirty.value = true
}

// ==================== 节点/边增删 ====================
/** 节点占位检测（含 24px 间距）与最近空闲网格位查找 */
function spotOccupied(x: number, y: number, width = NODE_W, height = NODE_H) {
  const pad = 24
  return nodes.value.some(n =>
    x < n.pos_x + nodeW(n) + pad && x + width + pad > n.pos_x &&
    y < n.pos_y + nodeH(n) + pad && y + height + pad > n.pos_y)
}

function findFreeSpot() {
  measureCanvas()
  const cx = (viewW.value / 2 - view.tx) / view.scale - NODE_W / 2
  const cy = (viewH.value / 2 - view.ty) / view.scale - NODE_H / 2
  const baseX = Math.max(0, Math.round(cx / GRID) * GRID)
  const baseY = Math.max(0, Math.round(cy / GRID) * GRID)
  if (!spotOccupied(baseX, baseY)) return { x: baseX, y: baseY }
  const stepX = NODE_W + 40
  const stepY = NODE_H + 40
  for (let r = 1; r <= 12; r++) {
    for (let dy = -r; dy <= r; dy++) {
      for (let dx = -r; dx <= r; dx++) {
        if (Math.max(Math.abs(dx), Math.abs(dy)) !== r) continue
        const x = Math.max(0, Math.round((baseX + dx * stepX) / GRID) * GRID)
        const y = Math.max(0, Math.round((baseY + dy * stepY) / GRID) * GRID)
        if (!spotOccupied(x, y)) return { x, y }
      }
    }
  }
  const maxX = nodes.value.reduce((m, n) => Math.max(m, n.pos_x + nodeW(n) + 40), 60)
  return { x: Math.round(maxX / GRID) * GRID, y: 60 }
}

function addNode() {
  const idx = nodes.value.length
  const id = tempId--
  const spot = findFreeSpot()
  nodes.value.push({
    id, chain_id: chainId.value!, name: `节点 ${idx + 1}`,
    target_type: 'host', host_id: null, host_name: '',
    host_group_id: null, host_group_name: '', icon: '',
    width: NODE_W, height: NODE_H, style: null,
    metrics: [], triggers: [],
    pos_x: spot.x, pos_y: spot.y,
    state: {
      base: 'unknown', final: 'unknown', blame_path: [], score: null,
      group_host_count: null, group_abnormal_hosts: [], group_unknown_hosts: [],
    },
  })
  dirty.value = true
  selectSingleNode(id)
  commitHistory()
  ensureNodeVisible(nodes.value[nodes.value.length - 1])
}

function setNodeSize(n: BizNode, width?: number, height?: number) {
  const w = Math.round(width ?? nodeW(n))
  const h = Math.round(height ?? nodeH(n))
  const clampedW = Math.min(NODE_MAX_W, Math.max(NODE_MIN_W, Number.isFinite(w) ? w : NODE_W))
  const clampedH = Math.min(NODE_MAX_H, Math.max(NODE_MIN_H, Number.isFinite(h) ? h : NODE_H))
  if (clampedW === nodeW(n) && clampedH === nodeH(n)) return
  n.width = clampedW
  n.height = clampedH
  dirty.value = true
  scheduleHistoryCommit('node-size')
  nextTick(() => ensureSelectionVisible())
}

function resetNodeSize(n: BizNode) {
  if (nodeW(n) === NODE_W && nodeH(n) === NODE_H) return
  n.width = NODE_W
  n.height = NODE_H
  dirty.value = true
  scheduleHistoryCommit('node-size')
  nextTick(() => ensureSelectionVisible())
}

function annotationSpot(width: number, height: number) {
  measureCanvas()
  const reserve = drawerReserveWidth()
  const cx = ((viewW.value - reserve) / 2 - view.tx) / view.scale - width / 2
  const cy = (viewH.value / 2 - view.ty) / view.scale - height / 2
  let x = Math.max(0, Math.round(Math.max(0, cx) / GRID) * GRID)
  let y = Math.max(0, Math.round(Math.max(0, cy) / GRID) * GRID)
  const occupied = (px: number, py: number) => annotations.value.some(a =>
    px < a.x + a.width + 16 && px + width + 16 > a.x &&
    py < a.y + a.height + 16 && py + height + 16 > a.y)
  for (let i = 0; i < 24 && occupied(x, y); i++) {
    x = Math.round((x + 24) / GRID) * GRID
    y = Math.round((y + 24) / GRID) * GRID
  }
  return { x, y }
}

function addAnnotation(type: BizAnnotationType) {
  const def = ANNOTATION_DEFAULTS[type]
  const spot = annotationSpot(def.width, def.height)
  const a: BizAnnotation = {
    id: nextAnnotationTempId(),
    type,
    x: spot.x,
    y: spot.y,
    width: def.width,
    height: def.height,
    title: def.title,
    text: def.text,
    color: type === 'divider' ? 'gray' : type === 'frame' ? 'purple' : 'blue',
    font_size: 14,
    align: 'left',
  }
  annotations.value.push(a)
  selectAnnotation(a)
  dirty.value = true
  commitHistory()
  nextTick(() => ensureSelectionVisible())
}

function removeAnnotation(a: BizAnnotation) {
  annotations.value = annotations.value.filter(x => x.id !== a.id)
  if (selectedAnnotationId.value === a.id) selectedAnnotationId.value = null
  dirty.value = true
  commitHistory()
}

function setAnnotationSize(a: BizAnnotation, width?: number, height?: number) {
  const min = ANNOTATION_MIN_DIM[a.type]
  const w = Math.round(width ?? a.width)
  const h = Math.round(height ?? a.height)
  a.width = Math.min(ANNOTATION_MAX_W, Math.max(min.width, Number.isFinite(w) ? w : a.width))
  a.height = Math.min(ANNOTATION_MAX_H, Math.max(min.height, Number.isFinite(h) ? h : a.height))
  dirty.value = true
  scheduleHistoryCommit('annotation-size')
  nextTick(() => ensureSelectionVisible())
}

function onAnnotationColorChange(a: BizAnnotation, color: BizAnnotationColor) {
  a.color = color
  dirty.value = true
  scheduleHistoryCommit('annotation-style')
}

function setAnnotationAlign(a: BizAnnotation, align: BizAnnotationAlign) {
  if (a.align === align) return
  a.align = align
  dirty.value = true
  scheduleHistoryCommit('annotation-style')
}

function removeNode(n: BizNode) {
  nodes.value = nodes.value.filter(x => x.id !== n.id)
  edges.value = edges.value.filter(e => e.source_id !== n.id && e.target_id !== n.id)
  rootIds.value = rootIds.value.filter(x => x !== n.id)
  selectedNodes.value = selectedNodes.value.filter(id => id !== n.id)
  selectedEdges.value = selectedEdges.value.filter(id => edges.value.some(e => e.id === id))
  if (!selectedNodes.value.length && !selectedEdges.value.length && !selectedAnnotation.value) clearSelection()
  dirty.value = true
  commitHistory()
}

function removeEdge(e: BizEdge) {
  edges.value = edges.value.filter(x => x.id !== e.id)
  selectedEdges.value = selectedEdges.value.filter(id => id !== e.id)
  if (!selectedNodes.value.length && !selectedEdges.value.length && !selectedAnnotation.value) clearSelection()
  dirty.value = true
  commitHistory()
}

/** 写入边线条样式：null/undefined/空串/'default'/false = 删除该项；rainbow 与 color 互斥 */
function setEdgeStyle(key: keyof BizEdgeStyle, val: unknown) {
  const e = selectedEdge.value
  if (!e) return
  const st: Record<string, unknown> = { ...(e.style || {}) }
  if (val == null || val === '' || val === 'default' || val === false) delete st[key]
  else st[key] = val
  if (key === 'rainbow' && val) delete st.color
  if (key === 'color' && val) delete st.rainbow
  e.style = Object.keys(st).length ? (st as BizEdgeStyle) : null
  dirty.value = true
  scheduleHistoryCommit('edge-style')
}

/** 写入节点框样式：null/空串 = 删除该项回退默认 */
function setNodeStyle(key: keyof BizNodeStyle, val: unknown) {
  const n = selectedNode.value
  if (!n) return
  const st: Record<string, string> = { ...(n.style || {}) }
  if (val == null || val === '') delete st[key]
  else st[key] = String(val)
  n.style = Object.keys(st).length ? (st as BizNodeStyle) : null
  dirty.value = true
  scheduleHistoryCommit('node-style')
}

/** Kahn 拓扑环检测（与后端 detect_cycle 同口径）：返回是否有环 */
function hasCycle(extra?: { source_id: number; target_id: number }, excludeEdgeId?: number): boolean {
  const ids = nodes.value.map(n => n.id)
  const indeg = new Map<number, number>(ids.map(i => [i, 0]))
  const adj = new Map<number, number[]>(ids.map(i => [i, []]))
  const all: Array<{ source_id: number; target_id: number }> =
    edges.value.filter(e => excludeEdgeId == null || e.id !== excludeEdgeId)
  if (extra) all.push(extra)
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

function validateLinkEndpoints(sourceId: number, targetId: number, excludeEdgeId?: number): string | null {
  if (sourceId === targetId) return '节点不能依赖自身'
  if (edges.value.some(e => e.id !== excludeEdgeId && e.source_id === sourceId && e.target_id === targetId)) {
    return '该依赖边已存在'
  }
  if (hasCycle({ source_id: sourceId, target_id: targetId }, excludeEdgeId)) return '该连线会形成循环依赖'
  return null
}

function tryAddEdge(sourceId: number, targetId: number, sourceSide: Side, targetSide: Side): boolean {
  const reason = validateLinkEndpoints(sourceId, targetId)
  if (reason) {
    if (reason.includes('循环')) ElMessage.warning(`${reason}，已阻止`)
    else ElMessage.info(reason)
    return false
  }
  const e: BizEdge = {
    id: tempId--, chain_id: chainId.value!, source_id: sourceId, target_id: targetId,
    strength: 'strong', item_links: [], source_side: sourceSide, target_side: targetSide, style: null,
  }
  edges.value.push(e)
  dirty.value = true
  selectEdge(e)
  commitHistory()
  return true
}

// ==================== 画布交互：视口平移 / 节点拖拽 / 连线 / 改接 ====================
const svgEl = ref<SVGSVGElement | null>(null)
const spaceDown = ref(false)
const panning = ref<{
  pointerId: number; startX: number; startY: number; origTx: number; origTy: number
  moved: boolean; clearOnClick: boolean
} | null>(null)
const dragging = ref<{
  id: number; pointerId: number; startX: number; startY: number; origX: number; origY: number
  origins: Array<{ id: number; x: number; y: number }>
  moved: boolean; dirtyBefore: boolean
} | null>(null)
const nodeResize = ref<{
  id: number; pointerId: number; corner: ResizeCorner
  startX: number; startY: number; origX: number; origY: number; origWidth: number; origHeight: number
  moved: boolean; dirtyBefore: boolean
} | null>(null)
const annotationDrag = ref<{
  id: number; pointerId: number; mode: 'move' | 'resize'; corner?: ResizeCorner
  startX: number; startY: number; origX: number; origY: number; origWidth: number; origHeight: number
  moved: boolean; dirtyBefore: boolean
} | null>(null)

type LinkMode = 'create' | 'rewire-source' | 'rewire-target'
interface LinkTarget { nodeId: number; side: Side; valid: boolean; reason?: string }
const linking = ref<{
  pointerId: number; mode: LinkMode; edgeId?: number; sourceId?: number; sourceSide?: Side
  fixedNodeId?: number; x1: number; y1: number; x2: number; y2: number
} | null>(null)
const linkTarget = ref<LinkTarget | null>(null)

function svgPoint(ev: PointerEvent) {
  const el = svgEl.value
  if (!el) return { x: 0, y: 0 }
  const r = el.getBoundingClientRect()
  return {
    x: (ev.clientX - r.left - view.tx) / view.scale,
    y: (ev.clientY - r.top - view.ty) / view.scale,
  }
}

// ─── 视口平移 ───
function attachPanListeners() {
  window.addEventListener('pointermove', onPanMove)
  window.addEventListener('pointerup', onPanUp)
  window.addEventListener('pointercancel', onPanCancel)
  window.addEventListener('blur', onPanBlur)
}

function removePanListeners() {
  window.removeEventListener('pointermove', onPanMove)
  window.removeEventListener('pointerup', onPanUp)
  window.removeEventListener('pointercancel', onPanCancel)
  window.removeEventListener('blur', onPanBlur)
}

function beginPan(ev: PointerEvent, clearOnClick: boolean) {
  if (panning.value || dragging.value || nodeResize.value || annotationDrag.value || linking.value) return
  ev.preventDefault()
  measureCanvas()
  panning.value = {
    pointerId: ev.pointerId, startX: ev.clientX, startY: ev.clientY,
    origTx: view.tx, origTy: view.ty, moved: false, clearOnClick,
  }
  attachPanListeners()
}

function onCanvasPointerDown(ev: PointerEvent) {
  if (!detail.value) return
  const target = ev.target as Element | null
  const onBg = !!target && (target === svgEl.value || target.classList.contains('canvas-bg'))
  if (ev.button === 1 || (ev.button === 0 && spaceDown.value)) {
    beginPan(ev, false)
    return
  }
  if (ev.button !== 0 || !onBg) return
  if (ev.shiftKey && !ev.altKey) {
    beginMarquee(ev)
    return
  }
  beginPan(ev, true)
}

function onPanMove(ev: PointerEvent) {
  const p = panning.value
  if (!p || ev.pointerId !== p.pointerId) return
  const dx = ev.clientX - p.startX
  const dy = ev.clientY - p.startY
  if (Math.abs(dx) > 3 || Math.abs(dy) > 3) p.moved = true
  if (!p.moved) return
  view.tx = p.origTx + dx
  view.ty = p.origTy + dy
}

function onPanUp(ev: PointerEvent) {
  const p = panning.value
  if (!p || ev.pointerId !== p.pointerId) return
  removePanListeners()
  panning.value = null
  if (!p.moved && p.clearOnClick) clearSelection()
}

function onPanCancel(ev: PointerEvent) {
  const p = panning.value
  if (!p || ev.pointerId !== p.pointerId) return
  cancelPan()
}

function onPanBlur() { cancelPan() }

function cancelPan() {
  const p = panning.value
  removePanListeners()
  if (p) {
    view.tx = p.origTx
    view.ty = p.origTy
  }
  panning.value = null
}

// ─── 节点拖拽 ───
function attachDragListeners() {
  window.addEventListener('pointermove', onDragMove)
  window.addEventListener('pointerup', onDragUp)
  window.addEventListener('pointercancel', onDragCancel)
  window.addEventListener('blur', onDragBlur)
}

function removeDragListeners() {
  window.removeEventListener('pointermove', onDragMove)
  window.removeEventListener('pointerup', onDragUp)
  window.removeEventListener('pointercancel', onDragCancel)
  window.removeEventListener('blur', onDragBlur)
}

function onNodePointerDown(n: BizNode, ev: PointerEvent) {
  if (ev.button === 1 || (ev.button === 0 && spaceDown.value)) {
    beginPan(ev, false)
    return
  }
  if (ev.button !== 0 || panning.value || linking.value || nodeResize.value || annotationDrag.value) return
  ev.preventDefault()
  if (ev.shiftKey) {
    toggleNodeSelection(n.id)
    return
  }
  // pointerdown 即切换选中，抽屉内容与正在拖拽的节点保持一致；阻止拖拽中自动避让视口造成跳动
  if (!isNodeSelected(n)) selectSingleNode(n.id)
  const origins = nodes.value
    .filter(x => selectedNodes.value.includes(x.id))
    .map(x => ({ id: x.id, x: x.pos_x, y: x.pos_y }))
  if (!origins.some(o => o.id === n.id)) origins.push({ id: n.id, x: n.pos_x, y: n.pos_y })
  dragging.value = {
    id: n.id, pointerId: ev.pointerId, startX: ev.clientX, startY: ev.clientY,
    origX: n.pos_x, origY: n.pos_y, origins, moved: false, dirtyBefore: dirty.value,
  }
  attachDragListeners()
}

function onDragMove(ev: PointerEvent) {
  const d = dragging.value
  if (!d || ev.pointerId !== d.pointerId) return
  const screenDx = ev.clientX - d.startX
  const screenDy = ev.clientY - d.startY
  if (Math.abs(screenDx) > 3 || Math.abs(screenDy) > 3) d.moved = true
  if (!d.moved) return
  let dx = screenDx / view.scale
  let dy = screenDy / view.scale
  if (snapGrid.value && !ev.altKey) {
    dx = Math.round((d.origX + dx) / GRID) * GRID - d.origX
    dy = Math.round((d.origY + dy) / GRID) * GRID - d.origY
  }
  const minX = Math.min(...d.origins.map(o => o.x))
  const minY = Math.min(...d.origins.map(o => o.y))
  dx = Math.max(dx, -minX)
  dy = Math.max(dy, -minY)
  for (const o of d.origins) {
    const node = nodes.value.find(x => x.id === o.id)
    if (!node) continue
    node.pos_x = Math.max(0, Math.round(o.x + dx))
    node.pos_y = Math.max(0, Math.round(o.y + dy))
  }
  if (!dirty.value) dirty.value = true
}

function onDragUp(ev: PointerEvent) {
  const d = dragging.value
  if (!d || ev.pointerId !== d.pointerId) return
  removeDragListeners()
  dragging.value = null
  if (!d.moved) {
    selectSingleNode(d.id)
  } else {
    commitHistory('drag')
  }
  ensureSelectionVisible()
}

function onDragCancel(ev: PointerEvent) {
  const d = dragging.value
  if (!d || ev.pointerId !== d.pointerId) return
  cancelDrag()
}

function onDragBlur() { cancelDrag() }

function cancelDrag() {
  const d = dragging.value
  removeDragListeners()
  if (d && d.moved) {
    for (const o of d.origins) {
      const n = nodes.value.find(x => x.id === o.id)
      if (n) { n.pos_x = o.x; n.pos_y = o.y }
    }
    dirty.value = d.dirtyBefore
  }
  dragging.value = null
  if (d && selectedNodes.value.includes(d.id)) ensureSelectionVisible()
}

// ─── 节点缩放（角点手柄） ───
function attachNodeResizeListeners() {
  window.addEventListener('pointermove', onNodeResizeMove)
  window.addEventListener('pointerup', onNodeResizeUp)
  window.addEventListener('pointercancel', onNodeResizeCancel)
  window.addEventListener('blur', onNodeResizeBlur)
}

function removeNodeResizeListeners() {
  window.removeEventListener('pointermove', onNodeResizeMove)
  window.removeEventListener('pointerup', onNodeResizeUp)
  window.removeEventListener('pointercancel', onNodeResizeCancel)
  window.removeEventListener('blur', onNodeResizeBlur)
}

function onNodeResizeDown(n: BizNode, corner: ResizeCorner, ev: PointerEvent) {
  if (ev.button === 1 || (ev.button === 0 && spaceDown.value)) {
    beginPan(ev, false)
    return
  }
  if (ev.button !== 0 || panning.value || linking.value || dragging.value || annotationDrag.value || nodeResize.value) return
  ev.preventDefault()
  ev.stopPropagation()
  if (!isNodeSelected(n)) selectSingleNode(n.id)
  nodeResize.value = {
    id: n.id, pointerId: ev.pointerId, corner,
    startX: ev.clientX, startY: ev.clientY,
    origX: n.pos_x, origY: n.pos_y, origWidth: nodeW(n), origHeight: nodeH(n),
    moved: false, dirtyBefore: dirty.value,
  }
  attachNodeResizeListeners()
}

function onNodeResizeMove(ev: PointerEvent) {
  const r = nodeResize.value
  if (!r || ev.pointerId !== r.pointerId) return
  const screenDx = ev.clientX - r.startX
  const screenDy = ev.clientY - r.startY
  if (Math.abs(screenDx) > 2 || Math.abs(screenDy) > 2) r.moved = true
  if (!r.moved) return
  const n = nodes.value.find(x => x.id === r.id)
  if (!n) return
  const box = resizeBox(
    { x: r.origX, y: r.origY, width: r.origWidth, height: r.origHeight },
    r.corner, screenDx / view.scale, screenDy / view.scale,
    NODE_MIN_W, NODE_MIN_H, NODE_MAX_W, NODE_MAX_H,
    snapGrid.value && !ev.altKey, ev.shiftKey,
  )
  n.pos_x = box.x
  n.pos_y = box.y
  n.width = box.width
  n.height = box.height
  if (!dirty.value) dirty.value = true
}

function onNodeResizeUp(ev: PointerEvent) {
  const r = nodeResize.value
  if (!r || ev.pointerId !== r.pointerId) return
  removeNodeResizeListeners()
  nodeResize.value = null
  if (r.moved) commitHistory('node-resize')
  ensureSelectionVisible()
}

function onNodeResizeCancel(ev: PointerEvent) {
  const r = nodeResize.value
  if (!r || ev.pointerId !== r.pointerId) return
  cancelNodeResize()
}

function onNodeResizeBlur() { cancelNodeResize() }

function cancelNodeResize() {
  const r = nodeResize.value
  removeNodeResizeListeners()
  if (r && r.moved) {
    const n = nodes.value.find(x => x.id === r.id)
    if (n) {
      n.pos_x = r.origX
      n.pos_y = r.origY
      n.width = r.origWidth
      n.height = r.origHeight
    }
    dirty.value = r.dirtyBefore
  }
  nodeResize.value = null
  if (r && selectedNodes.value.includes(r.id)) ensureSelectionVisible()
}

// ─── 注释组件拖拽 / 缩放 ───
function attachAnnotationListeners() {
  window.addEventListener('pointermove', onAnnotationMove)
  window.addEventListener('pointerup', onAnnotationUp)
  window.addEventListener('pointercancel', onAnnotationCancel)
  window.addEventListener('blur', onAnnotationBlur)
}

function removeAnnotationListeners() {
  window.removeEventListener('pointermove', onAnnotationMove)
  window.removeEventListener('pointerup', onAnnotationUp)
  window.removeEventListener('pointercancel', onAnnotationCancel)
  window.removeEventListener('blur', onAnnotationBlur)
}

function onAnnotationPointerDown(a: BizAnnotation, ev: PointerEvent) {
  if (ev.button === 1 || (ev.button === 0 && spaceDown.value)) {
    beginPan(ev, false)
    return
  }
  if (ev.button !== 0 || panning.value || linking.value || dragging.value || nodeResize.value || annotationDrag.value) return
  ev.preventDefault()
  ev.stopPropagation()
  selectAnnotation(a)
  annotationDrag.value = {
    id: a.id, pointerId: ev.pointerId, mode: 'move',
    startX: ev.clientX, startY: ev.clientY,
    origX: a.x, origY: a.y, origWidth: a.width, origHeight: a.height,
    moved: false, dirtyBefore: dirty.value,
  }
  attachAnnotationListeners()
}

function onAnnotationResizeDown(a: BizAnnotation, corner: ResizeCorner, ev: PointerEvent) {
  if (ev.button === 1 || (ev.button === 0 && spaceDown.value)) {
    beginPan(ev, false)
    return
  }
  if (ev.button !== 0 || panning.value || linking.value || dragging.value || nodeResize.value || annotationDrag.value) return
  ev.preventDefault()
  ev.stopPropagation()
  selectAnnotation(a)
  annotationDrag.value = {
    id: a.id, pointerId: ev.pointerId, mode: 'resize', corner,
    startX: ev.clientX, startY: ev.clientY,
    origX: a.x, origY: a.y, origWidth: a.width, origHeight: a.height,
    moved: false, dirtyBefore: dirty.value,
  }
  attachAnnotationListeners()
}

function onAnnotationMove(ev: PointerEvent) {
  const d = annotationDrag.value
  if (!d || ev.pointerId !== d.pointerId) return
  const screenDx = ev.clientX - d.startX
  const screenDy = ev.clientY - d.startY
  if (Math.abs(screenDx) > 2 || Math.abs(screenDy) > 2) d.moved = true
  if (!d.moved) return
  const a = annotations.value.find(x => x.id === d.id)
  if (!a) return
  let dx = screenDx / view.scale
  let dy = screenDy / view.scale
  if (d.mode === 'move') {
    if (snapGrid.value && !ev.altKey) {
      dx = Math.round((d.origX + dx) / GRID) * GRID - d.origX
      dy = Math.round((d.origY + dy) / GRID) * GRID - d.origY
    }
    a.x = Math.max(0, Math.round(d.origX + dx))
    a.y = Math.max(0, Math.round(d.origY + dy))
  } else if (d.corner) {
    const min = ANNOTATION_MIN_DIM[a.type]
    const box = resizeBox(
      { x: d.origX, y: d.origY, width: d.origWidth, height: d.origHeight },
      d.corner, dx, dy, min.width, min.height, ANNOTATION_MAX_W, ANNOTATION_MAX_H,
      snapGrid.value && !ev.altKey, ev.shiftKey,
    )
    a.x = box.x
    a.y = box.y
    a.width = box.width
    a.height = box.height
  }
  if (!dirty.value) dirty.value = true
}

function onAnnotationUp(ev: PointerEvent) {
  const d = annotationDrag.value
  if (!d || ev.pointerId !== d.pointerId) return
  removeAnnotationListeners()
  annotationDrag.value = null
  const a = annotations.value.find(x => x.id === d.id)
  if (d.moved) commitHistory(d.mode === 'move' ? 'annotation-move' : 'annotation-resize')
  else if (a) selectAnnotation(a)
  ensureSelectionVisible()
}

function onAnnotationCancel(ev: PointerEvent) {
  const d = annotationDrag.value
  if (!d || ev.pointerId !== d.pointerId) return
  cancelAnnotationDrag()
}

function onAnnotationBlur() { cancelAnnotationDrag() }

function cancelAnnotationDrag() {
  const d = annotationDrag.value
  removeAnnotationListeners()
  if (d && d.moved) {
    const a = annotations.value.find(x => x.id === d.id)
    if (a) {
      a.x = d.origX
      a.y = d.origY
      a.width = d.origWidth
      a.height = d.origHeight
    }
    dirty.value = d.dirtyBefore
  }
  annotationDrag.value = null
  if (d && selectedAnnotationId.value === d.id) ensureSelectionVisible()
}

// ─── 框选（Shift + 拖空白） ───
const marquee = ref<{
  pointerId: number; startX: number; startY: number; x: number; y: number; w: number; h: number; moved: boolean
} | null>(null)

function attachMarqueeListeners() {
  window.addEventListener('pointermove', onMarqueeMove)
  window.addEventListener('pointerup', onMarqueeUp)
  window.addEventListener('pointercancel', onMarqueeCancel)
  window.addEventListener('blur', onMarqueeBlur)
}

function removeMarqueeListeners() {
  window.removeEventListener('pointermove', onMarqueeMove)
  window.removeEventListener('pointerup', onMarqueeUp)
  window.removeEventListener('pointercancel', onMarqueeCancel)
  window.removeEventListener('blur', onMarqueeBlur)
}

function beginMarquee(ev: PointerEvent) {
  if (marquee.value || panning.value || dragging.value || nodeResize.value || annotationDrag.value || linking.value) return
  ev.preventDefault()
  measureCanvas()
  const p = svgPoint(ev)
  marquee.value = {
    pointerId: ev.pointerId, startX: p.x, startY: p.y,
    x: p.x, y: p.y, w: 0, h: 0, moved: false,
  }
  attachMarqueeListeners()
}

function onMarqueeMove(ev: PointerEvent) {
  const m = marquee.value
  if (!m || ev.pointerId !== m.pointerId) return
  const p = svgPoint(ev)
  const dx = p.x - m.startX
  const dy = p.y - m.startY
  if (Math.hypot(dx, dy) > 3 / view.scale) m.moved = true
  if (!m.moved) return
  m.x = Math.min(m.startX, p.x)
  m.y = Math.min(m.startY, p.y)
  m.w = Math.abs(dx)
  m.h = Math.abs(dy)
}

function onMarqueeUp(ev: PointerEvent) {
  const m = marquee.value
  if (!m || ev.pointerId !== m.pointerId) return
  removeMarqueeListeners()
  marquee.value = null
  if (!m.moved) return
  const x2 = m.x + m.w
  const y2 = m.y + m.h
  const hitNodes = nodes.value.filter(n =>
    n.pos_x < x2 && n.pos_x + nodeW(n) > m.x && n.pos_y < y2 && n.pos_y + nodeH(n) > m.y)
  if (!hitNodes.length) { clearSelection(); return }
  const hitIds = new Set(hitNodes.map(n => n.id))
  const hitEdges = edges.value.filter(e => hitIds.has(e.source_id) && hitIds.has(e.target_id))
  chainSelected.value = false
  selectedAnnotationId.value = null
  selectedNodes.value = hitNodes.map(n => n.id)
  selectedEdges.value = hitEdges.map(e => e.id)
}

function onMarqueeCancel(ev: PointerEvent) {
  const m = marquee.value
  if (!m || ev.pointerId !== m.pointerId) return
  cancelMarquee()
}

function onMarqueeBlur() { cancelMarquee() }

function cancelMarquee() {
  removeMarqueeListeners()
  marquee.value = null
}

// ─── 网格 / 吸附 / 小地图 ───
const showGrid = ref(true)
const snapGrid = ref(true)
const showMinimap = ref(true)

function toggleGrid() { showGrid.value = !showGrid.value }
function toggleSnap() { snapGrid.value = !snapGrid.value }
function toggleMinimap() { showMinimap.value = !showMinimap.value }

const minimapBounds = computed(() => {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
  const add = (x: number, y: number, w: number, h: number) => {
    minX = Math.min(minX, x); minY = Math.min(minY, y)
    maxX = Math.max(maxX, x + w); maxY = Math.max(maxY, y + h)
  }
  for (const n of nodes.value) add(n.pos_x, n.pos_y, nodeW(n), nodeH(n))
  for (const a of annotations.value) add(a.x, a.y, a.width, a.height)
  add(-view.tx / view.scale, -view.ty / view.scale, viewW.value / view.scale, viewH.value / view.scale)
  if (!Number.isFinite(minX)) return { minX: 0, minY: 0, maxX: 800, maxY: 500, w: 800, h: 500 }
  const pad = 60
  minX -= pad; minY -= pad; maxX += pad; maxY += pad
  return { minX, minY, maxX, maxY, w: maxX - minX, h: maxY - minY }
})
const minimapViewBox = computed(() => {
  const b = minimapBounds.value
  return `${b.minX} ${b.minY} ${b.w} ${b.h}`
})
const minimapViewport = computed(() => ({
  x: -view.tx / view.scale,
  y: -view.ty / view.scale,
  w: viewW.value / view.scale,
  h: viewH.value / view.scale,
}))

function onMinimapPointerDown(ev: PointerEvent) {
  ev.preventDefault()
  const r = (ev.currentTarget as HTMLElement).getBoundingClientRect()
  if (!r.width || !r.height) return
  const b = minimapBounds.value
  const fx = (ev.clientX - r.left) / r.width
  const fy = (ev.clientY - r.top) / r.height
  const wx = b.minX + fx * b.w
  const wy = b.minY + fy * b.h
  const availW = Math.max(200, viewW.value - drawerReserveWidth())
  view.tx = availW / 2 - wx * view.scale
  view.ty = viewH.value / 2 - wy * view.scale
}

// ─── 自动分层布局 / 对齐分布 ───
function autoLayout() {
  if (!detail.value || !nodes.value.length) return
  if (hasCycle()) {
    ElMessage.warning('依赖关系存在环，请先调整连线再整理布局')
    return
  }
  const ids = nodes.value.map(n => n.id)
  const indeg = new Map<number, number>(ids.map(id => [id, 0]))
  const out = new Map<number, number[]>(ids.map(id => [id, []]))
  for (const e of edges.value) {
    if (!indeg.has(e.source_id) || !indeg.has(e.target_id)) continue
    out.get(e.source_id)!.push(e.target_id)
    indeg.set(e.target_id, (indeg.get(e.target_id) || 0) + 1)
  }
  const layer = new Map<number, number>(ids.map(id => [id, 0]))
  const queue = ids.filter(id => indeg.get(id) === 0)
  while (queue.length) {
    const cur = queue.shift()!
    for (const nxt of out.get(cur) || []) {
      layer.set(nxt, Math.max(layer.get(nxt) || 0, (layer.get(cur) || 0) + 1))
      indeg.set(nxt, (indeg.get(nxt) || 0) - 1)
      if (indeg.get(nxt) === 0) queue.push(nxt)
    }
  }
  const rows = new Map<number, number>()
  const colGap = Math.max(NODE_W, ...nodes.value.map(nodeW)) + 80
  const rowGap = Math.max(NODE_H, ...nodes.value.map(nodeH)) + 56
  const sorted = [...nodes.value].sort((a, b) => a.pos_y - b.pos_y || a.pos_x - b.pos_x || a.id - b.id)
  for (const n of sorted) {
    const l = layer.get(n.id) || 0
    const row = rows.get(l) || 0
    rows.set(l, row + 1)
    n.pos_x = 80 + l * colGap
    n.pos_y = 80 + row * rowGap
  }
  dirty.value = true
  commitHistory()
  nextTick(() => fitView())
}

function alignNodes(action: 'left' | 'top' | 'hspace' | 'vspace') {
  const picked = nodes.value.filter(n => selectedNodes.value.includes(n.id))
  if (picked.length < 2) return
  if (action === 'left') {
    const minX = Math.min(...picked.map(n => n.pos_x))
    for (const n of picked) n.pos_x = Math.max(0, minX)
  } else if (action === 'top') {
    const minY = Math.min(...picked.map(n => n.pos_y))
    for (const n of picked) n.pos_y = Math.max(0, minY)
  } else if (picked.length >= 3) {
    if (action === 'hspace') {
      picked.sort((a, b) => a.pos_x - b.pos_x || a.id - b.id)
      const first = picked[0].pos_x
      const last = picked[picked.length - 1].pos_x
      const step = (last - first) / (picked.length - 1)
      picked.forEach((n, i) => { n.pos_x = Math.max(0, Math.round((first + step * i) / GRID) * GRID) })
    } else {
      picked.sort((a, b) => a.pos_y - b.pos_y || a.id - b.id)
      const first = picked[0].pos_y
      const last = picked[picked.length - 1].pos_y
      const step = (last - first) / (picked.length - 1)
      picked.forEach((n, i) => { n.pos_y = Math.max(0, Math.round((first + step * i) / GRID) * GRID) })
    }
  } else {
    return
  }
  dirty.value = true
  commitHistory()
  nextTick(() => ensureSelectionVisible())
}

// ─── 连线 / 改接端点 ───
function isLinkTarget(n: BizNode) {
  return linkTarget.value?.nodeId === n.id && linking.value !== null
}

function nodeAtPoint(p: { x: number; y: number }, radius: number) {
  let best: BizNode | null = null
  let bestD = radius
  for (const n of nodes.value) {
    const cx = Math.max(n.pos_x, Math.min(p.x, n.pos_x + nodeW(n)))
    const cy = Math.max(n.pos_y, Math.min(p.y, n.pos_y + nodeH(n)))
    const d = Math.hypot(p.x - cx, p.y - cy)
    if (d <= bestD) { bestD = d; best = n }
  }
  return best
}

function nearestSide(n: BizNode, p: { x: number; y: number }): Side {
  let best: Side = 'left'
  let bestD = Infinity
  for (const sd of SIDES) {
    const pp = portPoint(n, sd)
    const d2 = (pp.x - p.x) ** 2 + (pp.y - p.y) ** 2
    if (d2 < bestD) { bestD = d2; best = sd }
  }
  return best
}

function updateLinkTarget(p: { x: number; y: number }) {
  const l = linking.value
  if (!l) { linkTarget.value = null; return }
  const cand = nodeAtPoint(p, 18 / view.scale)
  if (!cand) {
    linkTarget.value = null
    if (l.mode === 'rewire-source') { l.x1 = p.x; l.y1 = p.y }
    else { l.x2 = p.x; l.y2 = p.y }
    return
  }
  const side = nearestSide(cand, p)
  let sourceId: number
  let targetId: number
  if (l.mode === 'create') {
    sourceId = l.sourceId!
    targetId = cand.id
  } else if (l.mode === 'rewire-target') {
    sourceId = l.fixedNodeId!
    targetId = cand.id
  } else {
    sourceId = cand.id
    targetId = l.fixedNodeId!
  }
  const reason = validateLinkEndpoints(sourceId, targetId, l.edgeId)
  linkTarget.value = { nodeId: cand.id, side, valid: !reason, reason: reason || undefined }
  const valid = !reason
  if (l.mode === 'rewire-source') {
    const pt = valid ? portPoint(cand, side) : p
    l.x1 = pt.x
    l.y1 = pt.y
  } else {
    const pt = valid ? portPoint(cand, side) : p
    l.x2 = pt.x
    l.y2 = pt.y
  }
}

function attachLinkListeners() {
  window.addEventListener('pointermove', onLinkMove)
  window.addEventListener('pointerup', onLinkUp)
  window.addEventListener('pointercancel', onLinkCancel)
  window.addEventListener('blur', onLinkBlur)
}

function removeLinkListeners() {
  window.removeEventListener('pointermove', onLinkMove)
  window.removeEventListener('pointerup', onLinkUp)
  window.removeEventListener('pointercancel', onLinkCancel)
  window.removeEventListener('blur', onLinkBlur)
}

function startLink(n: BizNode, sd: Side, ev: PointerEvent) {
  if (ev.button === 1 || (ev.button === 0 && spaceDown.value)) {
    beginPan(ev, false)
    return
  }
  if (ev.button !== 0 || panning.value || dragging.value || nodeResize.value || annotationDrag.value) return
  ev.preventDefault()
  const p = svgPoint(ev)
  const port = portPoint(n, sd)
  linking.value = {
    pointerId: ev.pointerId, mode: 'create', sourceId: n.id, sourceSide: sd,
    x1: port.x, y1: port.y, x2: p.x, y2: p.y,
  }
  linkTarget.value = null
  updateLinkTarget(p)
  attachLinkListeners()
}

function startRewire(e: BizEdge, end: 'source' | 'target', ev: PointerEvent) {
  if (ev.button !== 0 || spaceDown.value || panning.value || dragging.value || linking.value || nodeResize.value || annotationDrag.value) return
  ev.preventDefault()
  const ep = edgeEndpoints(e)
  if (!ep) return
  const p = svgPoint(ev)
  if (end === 'source') {
    linking.value = {
      pointerId: ev.pointerId, mode: 'rewire-source', edgeId: e.id, fixedNodeId: e.target_id,
      x1: p.x, y1: p.y, x2: ep.tx, y2: ep.ty,
    }
  } else {
    linking.value = {
      pointerId: ev.pointerId, mode: 'rewire-target', edgeId: e.id, fixedNodeId: e.source_id,
      x1: ep.sx, y1: ep.sy, x2: p.x, y2: p.y,
    }
  }
  linkTarget.value = null
  updateLinkTarget(p)
  attachLinkListeners()
}

function onLinkMove(ev: PointerEvent) {
  const l = linking.value
  if (!l || ev.pointerId !== l.pointerId) return
  updateLinkTarget(svgPoint(ev))
}

function onLinkUp(ev: PointerEvent) {
  const l = linking.value
  if (!l || ev.pointerId !== l.pointerId) return
  updateLinkTarget(svgPoint(ev))
  const target = linkTarget.value
  removeLinkListeners()
  linking.value = null
  linkTarget.value = null
  if (!target?.valid) return
  if (l.mode === 'create') {
    tryAddEdge(l.sourceId!, target.nodeId, l.sourceSide!, target.side)
    return
  }
  const edge = edges.value.find(e => e.id === l.edgeId)
  if (!edge) return
  if (l.mode === 'rewire-source') {
    edge.source_id = target.nodeId
    edge.source_side = target.side
  } else {
    edge.target_id = target.nodeId
    edge.target_side = target.side
  }
  dirty.value = true
  commitHistory()
}

function onLinkCancel(ev: PointerEvent) {
  const l = linking.value
  if (!l || ev.pointerId !== l.pointerId) return
  cancelLink()
}

function onLinkBlur() { cancelLink() }

function cancelLink() {
  removeLinkListeners()
  linking.value = null
  linkTarget.value = null
}

/** 边端点边侧：显式边侧仍朝目标方向时保留，否则按相对位置自动选边（节点移动后自动纠偏）；
 * 目标端点沿法线外偏 2px，箭头尖恰好落在节点边框上 */
function effectiveSides(e: BizEdge, s: BizNode, t: BizNode): [Side, Side] {
  const dx = t.pos_x - s.pos_x
  const dy = t.pos_y - s.pos_y
  const [aS, aT] = autoSides(s, t)
  const pick = (stored: string | null | undefined, auto: Side, sign: 1 | -1): Side => {
    if (!isSide(stored)) return auto
    const [nx, ny] = SIDE_N[stored]
    return (nx * dx + ny * dy) * sign > 0 ? stored : auto
  }
  return [pick(e.source_side, aS, 1), pick(e.target_side, aT, -1)]
}

function edgeEndpoints(e: BizEdge) {
  const s = nodes.value.find(n => n.id === e.source_id)
  const t = nodes.value.find(n => n.id === e.target_id)
  if (!s || !t) return null
  const [ss, ts] = effectiveSides(e, s, t)
  const p1 = portPoint(s, ss)
  const p2 = portPoint(t, ts)
  const [tnx, tny] = SIDE_N[ts]
  return {
    sx: p1.x, sy: p1.y, tx: p2.x, ty: p2.y,
    x1: p1.x, y1: p1.y, nx1: SIDE_N[ss][0], ny1: SIDE_N[ss][1],
    x2: p2.x + tnx * 2, y2: p2.y + tny * 2, nx2: tnx, ny2: tny,
  }
}

const selectedEdgeEndpoints = computed(() =>
  selectedEdge.value ? edgeEndpoints(selectedEdge.value) : null)

/** 自然曲线：切线交汇点作圆滑转角；平行端口按距离/间距收敛手柄，近距节点不过冲打结 */
function edgeCurvePath(ep: EdgeGeometry) {
  const dx = ep.x2 - ep.x1
  const dy = ep.y2 - ep.y1
  const dist = Math.hypot(dx, dy) || 1
  const base = Math.min(120, dist * 0.35)
  let h1 = base
  let h2 = base
  const det = ep.nx1 * (-ep.ny2) - ep.ny1 * (-ep.nx2)
  if (Math.abs(det) > 1e-6) {
    const t = (dx * (-ep.ny2) - dy * (-ep.nx2)) / det
    const s = (ep.nx1 * dy - ep.ny1 * dx) / det
    if (t > 0 && s > 0) {
      h1 = Math.min(120, t * 2 / 3)
      h2 = Math.min(120, s * 2 / 3)
    }
  } else if (ep.nx1 * ep.nx2 + ep.ny1 * ep.ny2 < -0.5) {
    const sep1 = dx * ep.nx1 + dy * ep.ny1
    const sep2 = -dx * ep.nx2 - dy * ep.ny2
    h1 = Math.max(0, Math.min(base, sep1 * 0.5))
    h2 = Math.max(0, Math.min(base, sep2 * 0.5))
  }
  const c1 = { x: ep.x1 + ep.nx1 * h1, y: ep.y1 + ep.ny1 * h1 }
  const c2 = { x: ep.x2 + ep.nx2 * h2, y: ep.y2 + ep.ny2 * h2 }
  return `M ${edgePathPoint({ x: ep.x1, y: ep.y1 })} C ${edgePathPoint(c1)}, ${edgePathPoint(c2)}, ${edgePathPoint({ x: ep.x2, y: ep.y2 })}`
}

/** 边端点坐标与端口外法线（与 edgeEndpoints 返回值一致） */
type EdgeGeometry = {
  sx: number; sy: number; tx: number; ty: number
  x1: number; y1: number; x2: number; y2: number
  nx1: number; ny1: number; nx2: number; ny2: number
}
type EdgePathPoint = { x: number; y: number }

function edgePathPoint(p: EdgePathPoint) {
  return `${Math.round(p.x * 100) / 100} ${Math.round(p.y * 100) / 100}`
}

function dedupePathPoints(points: EdgePathPoint[]) {
  const out: EdgePathPoint[] = []
  for (const p of points) {
    const last = out[out.length - 1]
    if (!last || Math.abs(last.x - p.x) > 0.01 || Math.abs(last.y - p.y) > 0.01) out.push(p)
  }
  return out
}

/** 合并正交折线中同向共线的中间点；反向折返必须保留，避免路径穿回端口 */
function simplifyOrthoPoints(points: EdgePathPoint[]) {
  const out: EdgePathPoint[] = []
  for (const p of dedupePathPoints(points)) {
    while (out.length >= 2) {
      const a = out[out.length - 2]
      const b = out[out.length - 1]
      const cross = (b.x - a.x) * (p.y - b.y) - (b.y - a.y) * (p.x - b.x)
      const dot = (b.x - a.x) * (p.x - b.x) + (b.y - a.y) * (p.y - b.y)
      if (Math.abs(cross) < 0.01 && dot >= 0) out.pop()
      else break
    }
    out.push(p)
  }
  return out
}

/** 正交路由：先沿源端口外法线出线，最后沿目标端口外法线反向入线 */
function edgeOrthoPoints(ep: EdgeGeometry) {
  const start: EdgePathPoint = { x: ep.x1, y: ep.y1 }
  const end: EdgePathPoint = { x: ep.x2, y: ep.y2 }
  const dist = Math.hypot(ep.x2 - ep.x1, ep.y2 - ep.y1)
  const stub = Math.min(24, Math.max(10, dist * 0.25))
  const sStub: EdgePathPoint = { x: ep.x1 + ep.nx1 * stub, y: ep.y1 + ep.ny1 * stub }
  const tStub: EdgePathPoint = { x: ep.x2 + ep.nx2 * stub, y: ep.y2 + ep.ny2 * stub }
  const n1Horizontal = Math.abs(ep.nx1) > 0.5
  const n2Horizontal = Math.abs(ep.nx2) > 0.5
  let middle: EdgePathPoint[]
  if (n1Horizontal && n2Horizontal) {
    if (Math.abs(sStub.y - tStub.y) < 0.01) {
      middle = [sStub, tStub]
    } else {
      const midY = (sStub.y + tStub.y) / 2
      middle = [sStub, { x: sStub.x, y: midY }, { x: tStub.x, y: midY }, tStub]
    }
  } else if (!n1Horizontal && !n2Horizontal) {
    if (Math.abs(sStub.x - tStub.x) < 0.01) {
      middle = [sStub, tStub]
    } else {
      const midX = (sStub.x + tStub.x) / 2
      middle = [sStub, { x: midX, y: sStub.y }, { x: midX, y: tStub.y }, tStub]
    }
  } else if (n1Horizontal) {
    middle = [sStub, { x: tStub.x, y: sStub.y }, tStub]
  } else {
    middle = [sStub, { x: sStub.x, y: tStub.y }, tStub]
  }
  return simplifyOrthoPoints([start, ...middle, end])
}

function edgeOrthoPath(points: EdgePathPoint[]) {
  return points.map((p, i) => `${i === 0 ? 'M' : 'L'} ${edgePathPoint(p)}`).join(' ')
}

/** 圆角正交折线：在直角拐点用二次贝塞尔小圆角过渡 */
function edgeRoundedPath(points: EdgePathPoint[]) {
  if (points.length < 3) return edgeOrthoPath(points)
  const parts: string[] = [`M ${edgePathPoint(points[0])}`]
  for (let i = 1; i < points.length - 1; i++) {
    const prev = points[i - 1]
    const cur = points[i]
    const next = points[i + 1]
    const dPrev = Math.hypot(cur.x - prev.x, cur.y - prev.y)
    const dNext = Math.hypot(next.x - cur.x, next.y - cur.y)
    const radius = Math.min(12, dPrev / 2, dNext / 2)
    if (radius < 0.5) {
      parts.push(`L ${edgePathPoint(cur)}`)
      continue
    }
    const before = {
      x: cur.x + (prev.x - cur.x) * radius / dPrev,
      y: cur.y + (prev.y - cur.y) * radius / dPrev,
    }
    const after = {
      x: cur.x + (next.x - cur.x) * radius / dNext,
      y: cur.y + (next.y - cur.y) * radius / dNext,
    }
    parts.push(`L ${edgePathPoint(before)}`, `Q ${edgePathPoint(cur)} ${edgePathPoint(after)}`)
  }
  parts.push(`L ${edgePathPoint(points[points.length - 1])}`)
  return parts.join(' ')
}

/** 弧线：优先取两侧端口外法线射线交汇点作二次控制点；平行/交点不可用时按弦法向鼓起 */
function edgeArcPath(ep: EdgeGeometry) {
  const dx = ep.x2 - ep.x1
  const dy = ep.y2 - ep.y1
  const dist = Math.hypot(dx, dy) || 1
  const det = ep.nx1 * (-ep.ny2) - ep.ny1 * (-ep.nx2)
  let ctrl: EdgePathPoint | null = null
  if (Math.abs(det) > 1e-6) {
    const t = (dx * (-ep.ny2) - dy * (-ep.nx2)) / det
    const s = (ep.nx1 * dy - ep.ny1 * dx) / det
    if (t > 0 && s > 0 && t <= 180 && s <= 180) {
      ctrl = { x: ep.x1 + ep.nx1 * t, y: ep.y1 + ep.ny1 * t }
    }
  }
  if (!ctrl) {
    const bend = Math.min(90, Math.max(20, dist * 0.28))
    const px = -dy / dist
    const py = dx / dist
    const cross = ep.nx1 * ep.ny2 - ep.ny1 * ep.nx2
    const sign = cross < 0 ? -1 : 1
    ctrl = { x: (ep.x1 + ep.x2) / 2 + px * bend * sign, y: (ep.y1 + ep.y2) / 2 + py * bend * sign }
  }
  return `M ${edgePathPoint({ x: ep.x1, y: ep.y1 })} Q ${edgePathPoint(ctrl)} ${edgePathPoint({ x: ep.x2, y: ep.y2 })}`
}

/** 渲染路径：直线/自然曲线/正交折线/圆角折线/弧线，全部由同一 d 驱动底边、流动层与命中区 */
function edgePath(e: BizEdge) {
  const ep = edgeEndpoints(e)
  if (!ep) return null
  const shape = e.style?.shape
  if (shape === 'ortho' || shape === 'rounded') {
    const points = edgeOrthoPoints(ep)
    return { d: shape === 'rounded' ? edgeRoundedPath(points) : edgeOrthoPath(points) }
  }
  if (shape === 'arc') return { d: edgeArcPath(ep) }
  if (shape === 'curve') return { d: edgeCurvePath(ep) }
  return { d: `M ${ep.x1} ${ep.y1} L ${ep.x2} ${ep.y2}` }
}

/** 故障传播路径：chainStatus.blame_path = [短板根节点, ..., 根因节点]，连续节点对对应 source -> target 边 */
const faultPathEdgeIds = computed(() => {
  const path = chainStatus.value.blame_path || []
  const ids = new Set<number>()
  if (path.length < 2) return ids
  for (const e of edges.value) {
    for (let i = 0; i + 1 < path.length; i++) {
      if (e.source_id === path[i] && e.target_id === path[i + 1]) { ids.add(e.id); break }
    }
  }
  return ids
})

function isFaultPathEdge(e: BizEdge) {
  return faultPathEdgeIds.value.has(e.id)
}

function edgeTitle(e: BizEdge) {
  const strength = e.strength === 'weak' ? '弱依赖' : '强依赖'
  const fault = isFaultPathEdge(e) ? ' · 故障传播路径' : ''
  return `${nodeName(e.source_id)} → 依赖 → ${nodeName(e.target_id)} · ${strength}${fault}`
}

const RAINBOW_STOPS = [
  { offset: '0%', color: 'var(--c-blue)' },
  { offset: '25%', color: 'var(--c-purple)' },
  { offset: '50%', color: 'var(--c-danger)' },
  { offset: '75%', color: 'var(--c-warning)' },
  { offset: '100%', color: 'var(--c-ok)' },
]

function edgeRainbowGradientId(e: BizEdge) {
  return `biz-edge-rainbow-${e.id < 0 ? `tmp-${Math.abs(e.id)}` : `id-${e.id}`}`
}

/** 彩虹边渐变：按端点世界坐标线性铺色，水平/垂直边都不退化 */
const rainbowEdgeGradients = computed(() =>
  edges.value
    .filter(e => e.style?.rainbow)
    .map(e => {
      const ep = edgeEndpoints(e)
      if (!ep) return null
      let x2 = ep.x2
      let y2 = ep.y2
      if (Math.hypot(x2 - ep.x1, y2 - ep.y1) < 0.01) x2 = ep.x1 + 1
      return { id: edgeRainbowGradientId(e), x1: ep.x1, y1: ep.y1, x2, y2 }
    })
    .filter((g): g is { id: string; x1: number; y1: number; x2: number; y2: number } => g !== null)
)

/** 实际虚线模式：选中/故障路径强制实线覆盖 */
function edgeDashPattern(e: BizEdge) {
  if (isEdgeSelected(e) || isFaultPathEdge(e)) return null
  const dash = e.style?.dash
  if (dash === 'solid') return null
  if (dash === 'dashed') return '6 4'
  if (dash === 'dotted') return '0.1 5'
  if (dash === 'dashdot') return '10 4 2 4'
  return e.strength === 'weak' ? '5 4' : null
}

/** 边内联视觉优先级：选中态 > 故障传播路径 > 彩虹/自定义样式 > 语义默认 */
function edgeVisual(e: BizEdge): Record<string, string> {
  const st = e.style || {}
  const sel = isEdgeSelected(e)
  const fault = isFaultPathEdge(e)
  const weak = e.strength === 'weak'
  let stroke: string
  let width: number
  if (sel) {
    stroke = 'var(--c-blue)'
    width = 2.4
  } else if (fault) {
    stroke = 'var(--c-danger)'
    width = 2.4
  } else {
    stroke = st.rainbow ? `url(#${edgeRainbowGradientId(e)})` : (st.color || (weak ? 'var(--c-text-muted)' : 'var(--c-text-sub)'))
    width = st.width ?? 1.6
  }
  const dash = edgeDashPattern(e)
  const out: Record<string, string> = {
    stroke,
    strokeWidth: String(width),
    // 内联显式写 none：覆盖 .weak class 的 dasharray，保证「实线」与高优先级路径生效
    strokeDasharray: dash ?? 'none',
  }
  if (dash) {
    const period = dash.split(' ').reduce((sum, part) => sum + Number(part), 0)
    out['--edge-dash-period'] = String(period)
  }
  if (st.dash === 'dotted' && !sel && !fault) out.strokeLinecap = 'round'
  return out
}

const edgeAnimationEnabled = computed(() => edges.value.length <= EDGE_ANIMATION_LIMIT)

/** 所有边默认流动，超过 200 条边关闭动画；减少动态偏好由 CSS 隐藏/停用 */
function showEdgeFlow(_e: BizEdge) {
  return edgeAnimationEnabled.value
}

/** 虚线/点线/点划线底边同步行进；选中/故障实线不参与 */
function showEdgeDashFlow(e: BizEdge) {
  return edgeAnimationEnabled.value && !!edgeDashPattern(e)
}

/** 边流动动效：选中蓝、故障红、彩虹白、自定义色跟随；保留弱依赖更慢语义 */
function edgeFlowStyle(e: BizEdge): Record<string, string> {
  const sel = isEdgeSelected(e)
  const fault = isFaultPathEdge(e) && !sel
  const weak = e.strength === 'weak'
  const st = e.style || {}
  let stroke = 'var(--c-blue)'
  if (fault) stroke = 'var(--c-danger)'
  else if (!sel) {
    if (st.rainbow) stroke = 'rgba(255,255,255,0.9)'
    else if (st.color) stroke = st.color
  }
  const duration = sel ? '1.4s' : fault ? '1.1s' : weak ? '2.6s' : '1.8s'
  return { stroke, animationDuration: duration }
}

/** 自定义色箭头 marker：去重索引，与 defs 中 biz-arrow-c{i} 对应；彩虹边不占用自定义色 */
const customArrowColors = computed(() =>
  [...new Set(edges.value
    .filter(e => !e.style?.rainbow)
    .map(e => e.style?.color)
    .filter((c): c is string => !!c))])

function edgeArrow(e: BizEdge) {
  if (isEdgeSelected(e)) return 'url(#biz-arrow-active)'
  if (isFaultPathEdge(e)) return 'url(#biz-arrow-fault)'
  if (e.style?.rainbow) return 'url(#biz-arrow-rainbow)'
  const c = e.style?.color
  if (c) {
    const i = customArrowColors.value.indexOf(c)
    if (i >= 0) return `url(#biz-arrow-c${i})`
  }
  return e.strength === 'weak' ? 'url(#biz-arrow-weak)' : 'url(#biz-arrow)'
}

// ==================== 保存与状态刷新 ====================
function apiErrorInfo(err: unknown): { status?: number; detail: string } {
  const e = err as {
    response?: { status?: number; data?: { detail?: unknown } }
    message?: string
  }
  const raw = e?.response?.data?.detail
  let detail = ''
  if (typeof raw === 'string') detail = raw
  else if (Array.isArray(raw)) {
    detail = raw
      .map((item: { loc?: unknown[]; msg?: string }) =>
        `${(item?.loc || []).slice(1).join('.')}: ${item?.msg || ''}`)
      .filter(Boolean)
      .join('；')
  } else if (e?.message) detail = e.message
  return { status: e?.response?.status, detail }
}

/** 节点可作为 item_links 端点的监控项 key 集合 */
function nodeLinkKeys(id: number): Set<string> {
  const n = nodes.value.find(x => x.id === id)
  if (!n) return new Set()
  return new Set((n.metrics || []).map(m => (m.key_ || '').trim()).filter(Boolean))
}

async function retryLoadCanvas() {
  if (chainId.value == null) return
  await openCanvas(chainId.value)
}

async function reloadAfterConflict() {
  if (chainId.value == null) return
  await openCanvas(chainId.value)
}

async function save() {
  if (!detail.value || chainId.value == null) return
  saveError.value = ''
  saveConflict.value = false
  if (!detail.value.name.trim()) { ElMessage.warning('请填写链名称'); return }
  if (hasCycle()) { ElMessage.error('依赖关系存在环，请调整连线后再保存'); return }
  for (const n of nodes.value) {
    const label = n.name.trim() || '未命名节点'
    if (!n.name.trim()) { ElMessage.warning('节点名称不能为空'); return }
    if (isGroupNode(n)) {
      if (n.host_group_id == null) { ElMessage.warning(`节点「${label}」未选择主机群组`); return }
      if (n.host_id == null) { ElMessage.warning(`节点「${label}」未选择基准主机`); return }
    } else if (n.host_id == null) { ElMessage.warning(`节点「${label}」未选择主机`); return }
    if (!(n.metrics || []).length) { ElMessage.warning(`节点「${label}」未选择监控项`); return }
    if (!(n.triggers || []).length) { ElMessage.warning(`节点「${label}」未选择健康触发器`); return }
  }
  const seenEdgePairs = new Set<string>()
  for (const e of edges.value) {
    const edgePair = `${e.source_id}->${e.target_id}`
    if (seenEdgePairs.has(edgePair)) {
      ElMessage.error('依赖关系重复：同一对节点之间只能有一条依赖边'); return
    }
    seenEdgePairs.add(edgePair)
    const links = e.item_links || []
    if (links.some(l => !(l.source_key || '').trim() || !(l.target_key || '').trim())) {
      ElMessage.warning('监控项级关联存在未填写的行，请补全或删除'); return
    }
    const srcKeys = nodeLinkKeys(e.source_id)
    const tgtKeys = nodeLinkKeys(e.target_id)
    const srcNode = nodes.value.find(n => n.id === e.source_id)
    const tgtNode = nodes.value.find(n => n.id === e.target_id)
    const seenLinks = new Set<string>()
    for (const l of links) {
      const sk = (l.source_key || '').trim()
      const tk = (l.target_key || '').trim()
      if (!srcKeys.has(sk)) {
        const skName = srcNode?.metrics?.find(m => (m.key_ || '').trim() === sk)?.name || '所选监控项'
        ElMessage.warning(`监控项级关联的源监控项「${skName}」不属于节点「${srcNode?.name || '未知节点'}」`); return
      }
      if (!tgtKeys.has(tk)) {
        const tkName = tgtNode?.metrics?.find(m => (m.key_ || '').trim() === tk)?.name || '所选监控项'
        ElMessage.warning(`监控项级关联的目标监控项「${tkName}」不属于节点「${tgtNode?.name || '未知节点'}」`); return
      }
      const pairKey = `${sk}->${tk}`
      if (seenLinks.has(pairKey)) {
        ElMessage.warning('监控项级关联存在重复项，请删除重复行'); return
      }
      seenLinks.add(pairKey)
    }
  }
  const payload: BizChainSavePayload = {
    name: detail.value.name.trim(),
    description: detail.value.description,
    critical: detail.value.critical,
    sort_order: detail.value.sort_order,
    root_node_ids: rootIds.value,
    version: detail.value.version,
    nodes: nodes.value.map(n => ({
      id: n.id,
      name: n.name,
      target_type: n.target_type || 'host',
      host_id: n.host_id,
      host_name: n.host_name,
      host_group_id: isGroupNode(n) ? n.host_group_id : null,
      host_group_name: isGroupNode(n) ? (n.host_group_name || '') : '',
      icon: n.icon || '',
      metrics: (n.metrics || []).map(m => ({
        itemid: m.itemid, key_: m.key_, name: m.name, unit: m.unit || '',
      })),
      triggers: (n.triggers || []).map(t => {
        const base = {
          triggerid: t.triggerid, description: t.description, priority: t.priority,
          itemids: [...(t.itemids || [])],
        }
        return isGroupNode(n)
          ? { ...base, item_keys: [...(t.item_keys || [])], signature: triggerSignatureOf(t) }
          : base
      }),
      pos_x: n.pos_x,
      pos_y: n.pos_y,
      width: nodeW(n),
      height: nodeH(n),
      style: n.style ?? null,
    })),
    annotations: annotations.value.map(a => ({
      id: a.id,
      type: a.type,
      x: a.x,
      y: a.y,
      width: a.width,
      height: a.height,
      title: a.title,
      text: a.text,
      color: a.color,
      font_size: a.font_size,
      align: a.align,
    })),
    edges: edges.value.map(e => ({
      id: e.id, source_id: e.source_id, target_id: e.target_id, strength: e.strength,
      item_links: (e.item_links || []).map(l => ({
        source_key: (l.source_key || '').trim(),
        target_key: (l.target_key || '').trim(),
      })),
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
  } catch (err) {
    if (chainId.value !== cid) return
    const info = apiErrorInfo(err)
    saveConflict.value = info.status === 409
    saveError.value = info.detail || '保存失败，请重试'
  }
  finally { saving.value = false }
}

async function refreshStatus(silent = false) {
  const cid = chainId.value
  if (cid == null) return
  if (!silent) statusLoading.value = true
  try {
    const res = await bizAPI.status(cid, silent)
    if (chainId.value !== cid || mode.value !== 'canvas') return
    chainStatus.value = { status: res.status, score: res.score, blame_node_id: res.blame_node_id, blame_path: res.blame_path }
    for (const n of nodes.value) {
      const st = res.nodes?.[n.id]
      if (st) {
        n.state = {
          ...st,
          blame_path: [...(st.blame_path || [])],
          group_host_count: st.group_host_count ?? null,
          group_abnormal_hosts: [...(st.group_abnormal_hosts || [])],
          group_unknown_hosts: [...(st.group_unknown_hosts || [])],
        }
      }
    }
    statusError.value = ''
  } catch (err) {
    if (chainId.value !== cid || mode.value !== 'canvas') return
    statusError.value = apiErrorInfo(err).detail || '状态刷新失败'
  }
  finally { if (!silent && chainId.value === cid) statusLoading.value = false }
}

// ==================== 深链与编辑态保护 ====================
watch(() => route.params.id, async val => {
  const raw = Array.isArray(val) ? val[0] : val
  const next = raw == null || raw === '' ? '' : String(raw)
  if (mode.value === 'list') {
    if (!next) return
    const nid = Number(next)
    if (!Number.isFinite(nid) || nid <= 0) {
      void router.replace({ name: 'Business' })
      return
    }
    await openCanvas(nid, { fromRoute: true })
    return
  }
  const cur = chainId.value == null ? '' : String(chainId.value)
  if (next === cur) return
  if (!(await confirmDiscard())) {
    if (cur) void router.replace({ name: 'Business', params: { id: cur } })
    return
  }
  if (!next) {
    openSeq++
    stopPoll()
    mode.value = 'list'
    chainId.value = null
    detail.value = null
    resetCanvas()
    loadChains()
    return
  }
  const nid = Number(next)
  if (!Number.isFinite(nid) || nid <= 0) {
    void router.replace({ name: 'Business' })
    return
  }
  await openCanvas(nid, { fromRoute: true })
}, { immediate: true })

onBeforeRouteLeave(async () => {
  if (mode.value !== 'canvas') return true
  return confirmDiscard()
})

function onBeforeUnload(ev: BeforeUnloadEvent) {
  if (mode.value === 'canvas' && dirty.value) {
    ev.preventDefault()
    ev.returnValue = ''
  }
}

onMounted(() => {
  loadChains()
  window.addEventListener('keydown', onKeyDown)
  window.addEventListener('keyup', onKeyUp)
  window.addEventListener('blur', onWindowBlur)
  window.addEventListener('beforeunload', onBeforeUnload)
})
onBeforeUnmount(() => {
  openSeq++
  stopPoll()
  resizeObs?.disconnect()
  resizeObs = null
  window.removeEventListener('keydown', onKeyDown)
  window.removeEventListener('keyup', onKeyUp)
  window.removeEventListener('blur', onWindowBlur)
  window.removeEventListener('beforeunload', onBeforeUnload)
  cancelDrag()
  cancelLink()
  cancelPan()
})
</script>

<style scoped>
/* ===== 链列表 ===== */
.more-btn {
  width: 26px; height: 26px; display: inline-flex; align-items: center; justify-content: center;
  border: none; border-radius: 0; background: transparent;
  color: var(--c-text-muted); cursor: pointer; transition: all .15s ease;
}
.more-btn:hover { color: var(--c-blue-deep); background: var(--c-blue-soft); }
.cell-ops { display: flex; align-items: center; gap: 4px; }
.cell-ops .el-button.is-link { padding: 0 2px; height: 26px; font-size: 13px; gap: 4px; }
.cell-ops .el-button.is-link .el-icon { margin-right: 2px; }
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
.status-locate {
  height: 20px; padding: 0 6px; margin-left: 2px;
  border: 1px solid var(--c-border); border-radius: 0;
  background: var(--c-card); color: var(--c-blue); font-size: 12px; cursor: pointer;
}
.status-locate:hover { background: var(--c-soft-bg); border-color: var(--c-blue); }
.status-retry { color: var(--c-danger); border-color: var(--c-danger); }
.canvas-banner {
  display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
  padding: 8px 12px; margin-bottom: 12px; border: 1px solid var(--c-border); font-size: 13px;
}
.canvas-banner.conflict { background: var(--c-warn-soft); color: var(--c-warning-text); border-color: var(--c-warning); }
.canvas-banner.error { background: var(--c-danger-soft); color: var(--c-danger); border-color: var(--c-danger); }
.canvas-banner-actions { display: flex; gap: 6px; flex: none; }

/* ===== 画布 ===== */
:deep(.clickable-row) { cursor: pointer; }
.canvas-wrap {
  position: relative;
  border: 1px solid var(--c-border);
  border-radius: 0;
  overflow: hidden;
  height: calc(100dvh - 250px);
  min-height: 420px;
  background-color: var(--c-canvas-bg);
  background-image: var(--c-canvas-gradient);
  box-shadow: var(--c-canvas-inset-shadow);
}
.biz-canvas { display: block; touch-action: none; user-select: none; }
.biz-canvas.space-pan { cursor: grab; }
.biz-canvas.space-pan:active { cursor: grabbing; }
.grid-dot { fill: var(--c-text-muted); opacity: 0.38; }
.canvas-toolbar {
  position: absolute; top: 10px; right: 10px; z-index: 5;
  display: flex; align-items: center; flex-wrap: wrap; gap: 4px;
  max-width: calc(100% - 20px);
  padding: 4px 6px;
  background: var(--c-card);
  border: 1px solid var(--c-border);
  box-shadow: var(--shadow-card);
}
.canvas-toolbar button {
  height: 24px; min-width: 26px; padding: 0 6px;
  border: 1px solid transparent; background: transparent;
  color: var(--c-text); font-size: 12px; cursor: pointer;
}
.canvas-toolbar button:hover { background: var(--c-soft-bg); border-color: var(--c-border); }
.canvas-toolbar button.active { color: var(--c-blue); background: var(--c-blue-soft); border-color: var(--c-border); }
.canvas-toolbar button:disabled { opacity: .42; cursor: not-allowed; }
.canvas-toolbar button:disabled:hover { background: transparent; border-color: transparent; }
.toolbar-sep { width: 1px; height: 16px; background: var(--c-border); margin: 0 2px; flex: none; }
.canvas-wrap.has-drawer .canvas-toolbar { right: auto; left: 10px; max-width: calc(100% - 440px); }
.canvas-wrap.has-drawer .canvas-minimap { right: auto; left: 10px; bottom: 64px; }
.zoom-label { min-width: 40px; text-align: center; font-size: 12px; color: var(--c-text-sub); font-variant-numeric: tabular-nums; }
.canvas-minimap {
  position: absolute; right: 10px; bottom: 10px; z-index: 4;
  width: 180px; height: 110px;
  background: var(--c-card); border: 1px solid var(--c-border);
  box-shadow: var(--shadow-card); cursor: pointer; opacity: .92;
}
.canvas-minimap svg { display: block; width: 100%; height: 100%; }
.minimap-node { opacity: .55; }
.minimap-annotation { opacity: .35; stroke-width: 1; vector-effect: non-scaling-stroke; }
.minimap-viewport { fill: var(--c-canvas-viewport-fill); stroke: var(--c-blue); stroke-width: 1.2; vector-effect: non-scaling-stroke; }
.canvas-marquee {
  fill: var(--c-canvas-marquee-fill); stroke: var(--c-blue); stroke-width: 1.2;
  stroke-dasharray: 4 3; vector-effect: non-scaling-stroke; pointer-events: none;
}
.canvas-legend {
  position: absolute; left: 10px; bottom: 10px; z-index: 4;
  display: flex; align-items: center; flex-wrap: wrap; gap: 5px 10px;
  max-width: calc(100% - 210px); padding: 5px 8px;
  background: var(--c-card); border: 1px solid var(--c-border);
  font-size: 11px; line-height: 16px; color: var(--c-text-sub);
  pointer-events: none;
}
.lg-item { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; }
.lg-dot { width: 8px; height: 8px; border-radius: 50%; flex: none; }
.lg-root { font-style: normal; font-size: 10px; font-weight: 600; color: var(--c-blue-deep); }
.lg-sep { width: 1px; height: 12px; background: var(--c-border); }
.lg-line { display: inline-block; width: 20px; height: 0; border-top: 2px solid var(--c-text-sub); }
.lg-line.weak { border-top-style: dashed; border-top-color: var(--c-text-muted); }
.lg-line.fault { border-top-color: var(--c-danger); box-shadow: 0 0 0 1px var(--c-canvas-fault-glow); }
.canvas-empty { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; pointer-events: none; }
.canvas-error-panel {
  position: absolute; inset: 0; z-index: 6;
  display: flex; align-items: center; justify-content: center;
  background: var(--c-canvas-bg);
}
.biz-annotation { cursor: grab; touch-action: none; }
.biz-annotation:active { cursor: grabbing; }
.biz-annotation:focus { outline: none; }
.biz-annotation.selected .annotation-note-box,
.biz-annotation.selected .annotation-frame-box { stroke-width: 2.4; }
.biz-annotation:focus-visible .annotation-note-box,
.biz-annotation:focus-visible .annotation-frame-box { stroke-width: 2.4; }
.annotation-frame-box { stroke-width: 1.4; stroke-dasharray: 6 4; }
.annotation-note-box { stroke-width: 1.2; filter: var(--c-canvas-node-shadow); }
.annotation-note-accent { pointer-events: none; }
.annotation-hit-box { fill: transparent; pointer-events: all; }
.annotation-title { font-weight: 600; pointer-events: none; }
.annotation-body { fill: var(--c-text-sub); pointer-events: none; }
.annotation-text-body { fill: var(--c-text); }
.annotation-divider-line { stroke-width: 2; stroke-dasharray: 6 4; pointer-events: none; }
.annotation-selection-ring { fill: none; stroke: var(--c-blue); stroke-width: 1.6; stroke-dasharray: 4 3; pointer-events: none; }
.resize-handle { fill: var(--c-card); stroke: var(--c-blue); stroke-width: 1.8; touch-action: none; }
.resize-handle:hover { fill: var(--c-blue-soft); }
.node-resize-handles { pointer-events: none; }
.node-resize-handles .resize-handle { pointer-events: all; }
.biz-node { cursor: grab; touch-action: none; }
.biz-node:active { cursor: grabbing; }
.node-box { fill: var(--c-card); stroke-width: 1.6; filter: var(--c-canvas-node-shadow); transition: stroke-width .12s, filter .12s; }
.biz-node:hover .node-box { stroke-width: 2.1; filter: var(--c-canvas-node-hover-shadow); }
.biz-node:hover .node-name { fill: var(--c-blue-deep); }
.biz-node:hover .link-handle { fill: var(--c-blue-mid); }
.biz-node.selected .node-box { stroke-width: 2.4; }
.biz-node:focus { outline: none; }
.biz-node:focus-visible .node-box { stroke: var(--c-blue) !important; stroke-width: 2.8; filter: var(--c-canvas-node-focus-shadow); }
.biz-edge-group:focus { outline: none; }
.biz-edge-group:focus-visible .edge-hover { opacity: 0.35; }
.biz-edge-group:focus-visible .biz-edge { stroke-width: 2.4; }
.node-icon { fill: none; stroke: var(--c-text-sub); stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; pointer-events: none; }
.node-icon image { stroke: none; }
.node-status-dot { stroke: var(--c-card); stroke-width: 1.5; }
.node-group-mark { font-size: 11px; font-weight: 600; fill: var(--c-blue-deep); }
.node-name { font-size: 13px; font-weight: 600; fill: var(--c-text); }
.node-sub { font-size: 12px; fill: var(--c-text-muted); }
.node-score { font-size: 12px; font-weight: 600; }
.node-root { font-size: 12px; font-weight: 600; fill: var(--c-blue-deep); }
.node-link-ring { fill: none; stroke: var(--c-blue); stroke-width: 2.6; pointer-events: none; }
.node-link-ring.invalid { stroke: var(--c-danger); stroke-dasharray: 4 3; }
.link-reason { font-size: 12px; font-weight: 600; fill: var(--c-danger); pointer-events: none; paint-order: stroke; stroke: var(--c-card); stroke-width: 3px; }
.link-handle-g { cursor: crosshair; touch-action: none; }
.link-handle-hit { fill: transparent; }
.link-handle { fill: var(--c-blue-soft); stroke: var(--c-blue); stroke-width: 1.4; pointer-events: none; }
.link-handle-g:hover .link-handle { fill: var(--c-blue-mid); }
.edge-endpoint { fill: var(--c-card); stroke: var(--c-blue); stroke-width: 2; cursor: move; touch-action: none; }
.edge-endpoint:hover { fill: var(--c-blue-soft); }
.biz-edge { stroke: var(--c-text-sub); stroke-width: 1.6; }
.biz-edge.weak { stroke: var(--c-text-muted); stroke-dasharray: 5 4; }
.biz-edge.active { stroke: var(--c-blue); stroke-width: 2.4; }
.biz-edge.fault { stroke: var(--c-danger); stroke-width: 2.4; }
.biz-edge.active.fault { stroke: var(--c-blue); }
.biz-edge.linking { stroke: var(--c-blue); stroke-dasharray: 4 3; pointer-events: none; }
.biz-edge.linking.invalid { stroke: var(--c-danger); }
.biz-edge.dash-flow { animation: edge-dash-flow 1.2s linear infinite; }
.biz-edge.weak.dash-flow { animation-duration: 1.8s; }
.edge-hover {
  fill: none; stroke: var(--c-blue); stroke-width: 6;
  opacity: 0; pointer-events: none; transition: opacity .12s;
}
.biz-edge-group:hover .edge-hover { opacity: 0.14; }
.edge-hit { cursor: pointer; }
.edge-flow {
  stroke-width: 2.2;
  stroke-linecap: round;
  stroke-dasharray: 2 12;
  opacity: 0.42;
  pointer-events: none;
  animation: edge-flow 1.8s linear infinite;
}
.edge-flow.weak { stroke-width: 1.9; opacity: 0.26; }
.edge-flow.rainbow { stroke-width: 2.4; opacity: 0.7; }
.edge-flow.rainbow.weak { opacity: 0.45; }
.edge-flow.active { stroke-width: 3.8; opacity: 1; stroke-dasharray: 3 11; }
.edge-flow.fault { stroke-width: 3.8; opacity: 1; stroke-dasharray: 3 11; }
.edge-flow.active.fault { stroke: var(--c-blue); }
@keyframes edge-flow {
  from { stroke-dashoffset: 14; }
  to { stroke-dashoffset: 0; }
}
@keyframes edge-dash-flow {
  from { stroke-dashoffset: var(--edge-dash-period, 14); }
  to { stroke-dashoffset: 0; }
}
@media (prefers-reduced-motion: reduce) {
  .edge-flow { animation: none; display: none; }
  .biz-edge.dash-flow { animation: none; }
  .node-box, .edge-hover { transition: none; }
}
.arrow-head { fill: var(--c-text-sub); }
.arrow-weak { fill: var(--c-text-muted); }
.arrow-active { fill: var(--c-blue); }
.arrow-fault { fill: var(--c-danger); }
.arrow-invalid { fill: var(--c-danger); }

/* ===== 抽屉面板 ===== */
.drawer-tip { font-size: 12px; color: var(--c-text-muted); margin-left: 8px; }
.drawer-status { font-size: 12px; color: var(--c-text-sub); }
.drawer-hint { width: 100%; margin: 4px 0 0; line-height: 1.4; }
.icon-picker { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; width: 100%; }
.icon-choice {
  width: 34px; height: 34px; padding: 0; display: inline-flex; align-items: center; justify-content: center;
  border: 1px solid var(--c-border); background: var(--c-card); color: var(--c-text-sub);
  font-size: 12px; cursor: pointer; border-radius: 0;
}
.icon-choice:hover { border-color: var(--c-blue); color: var(--c-blue-deep); }
.icon-choice.active { border-color: var(--c-blue); background: var(--c-blue-soft); color: var(--c-blue-deep); }
.icon-choice img { width: 20px; height: 20px; object-fit: contain; display: block; }
.icon-svg { display: block; fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; }
.icon-upload { width: auto; padding: 0 10px; white-space: nowrap; }
.icon-custom-wrap { position: relative; display: inline-flex; }
.icon-del {
  position: absolute; top: -6px; right: -6px; width: 16px; height: 16px; padding: 0;
  border: 1px solid var(--c-border); border-radius: 50%; background: var(--c-card); color: var(--c-text-muted);
  font-size: 11px; line-height: 1; cursor: pointer; display: inline-flex; align-items: center; justify-content: center;
}
.icon-del:hover { color: var(--c-danger); border-color: var(--c-danger); }
.icon-file-input { display: none; }
.drawer-error { width: 100%; margin-top: 4px; display: flex; align-items: center; gap: 4px; font-size: 12px; color: var(--c-danger); }
.mono { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 12px; }
.multi-summary { margin-bottom: 14px; padding: 10px 12px; background: var(--c-soft-bg); border: 1px solid var(--c-border); }
.multi-count { font-size: 13px; font-weight: 600; color: var(--c-heading); }
.multi-summary .drawer-tip { margin: 6px 0 0; line-height: 1.5; }
.align-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.align-actions .el-button + .el-button { margin-left: 0; }
.size-row { display: flex; align-items: center; gap: 6px; width: 100%; }
.size-sep { font-size: 12px; color: var(--c-text-muted); }
.annotation-colors { display: flex; align-items: center; gap: 8px; }
.annotation-color-btn {
  width: 20px; height: 20px; padding: 0; border-radius: 50%;
  border: 2px solid transparent; cursor: pointer;
  box-shadow: 0 0 0 1px var(--c-border);
}
.annotation-color-btn.active { border-color: var(--c-card); box-shadow: 0 0 0 2px var(--c-blue); }
.annotation-tip { margin-left: 8px; }
.link-quick { display: flex; align-items: center; gap: 6px; width: 100%; }
.link-quick + .drawer-tip { margin-left: 0; margin-top: 4px; }
.edge-rel { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.edge-node { font-weight: 600; color: var(--c-heading); background: var(--c-tag-bg); border-radius: 0; padding: 3px 8px; font-size: 13px; }
.edge-arrow { font-size: 12px; color: var(--c-text-muted); }
.item-opt-key { float: right; color: var(--c-text-muted); font-size: 12px; margin-left: 8px; }
.item-opt-meta { float: right; display: inline-flex; align-items: center; gap: 6px; margin-left: 8px; }
.opt-problem { color: var(--c-danger); font-size: 12px; }
.item-links { width: 100%; display: flex; flex-direction: column; gap: 8px; }
.item-link-row { display: flex; align-items: center; gap: 6px; }
.item-links-tip { margin-left: 0; }
.edge-style { width: 100%; display: flex; flex-direction: column; gap: 8px; }
.edge-style-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.edge-style-label { width: 30px; flex: none; font-size: 12px; color: var(--c-text-sub); }
.node-style { width: 100%; display: flex; flex-direction: column; gap: 6px; }
.node-style-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.node-style-tip { margin-left: 0; line-height: 1.5; }
/* Dify 式：无遮罩侧弹（:modal=false），画布保留可见可交互：
   Element Plus 的根容器固定铺满全屏，这里透传画布区域事件，仅抽屉面板本身可交互 */
:global(.el-modal-drawer:has(> .biz-drawer)) { pointer-events: none; }
:global(.el-modal-drawer > .biz-drawer) { pointer-events: auto; }
</style>
