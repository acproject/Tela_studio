/* ============================================================================
 * Tela Studio Standalone Full-Screen Preset Workshop + Unified Beginner Preset Desk
 * 3 Ways to Build Presets (Workshop / Pro Capture / Universal ComfyUI+Preset Import)
 * -> Ultra-Clean 3-Step Beginner Creation Desk + Eiga Handoff
 * ========================================================================== */

import { state, store, VIDEO_SIZES, IMAGE_SIZES, PIKA_6STEP_KNOTS } from '../core/store-schema.js';
import { esc, numOr, toast, registerActions, invokeAction, syncLayoutStickyOffsets } from '../core/binding-actions.js';
import { callApiJson } from '../core/api-stream.js';
import { openModelsHighlight } from '../modals/system-modals.js';
import { setMode, setTask, syncLatentUpscale, syncChainedUpscale, syncControlField, renderExtraLoras, refreshCompatibilitySelects, syncSparkReblockReuse } from '../components/shared-panels.js';
import { setImgSubmode, syncImgField } from './image-upscale.js';
import { setSwapEngine, setVidSubmode, syncSwapField, syncVidField, onVidDurPreset, drawSig, syncBeginnerRecipeSelect, updateBeginnerSyncBanner } from './video-swap.js';
import { applyRecipe, renderRecipePills, schedulePreview } from './preflight-queue.js';

const _PW_DEFAULT_RECIPE_KEY = 'tela.ui.default_workshop_recipe';
const _PW_CZX15_KNOTS = '1,0.99,0.975,0.95,0.915,0.87,0.81,0.735,0.645,0.545,0.435,0.325,0.22,0.13,0.055,0';

function _pwMakeSlots(ov = {}) {
  return {
    base: { target_task: 'video', submode: 'standard', prefer_role: 'auto_submode', checkpoint: 'auto', dit_quant: 'auto', attn_quant: 'auto', vae_dec_quant: 'int8', aspect: '16:9', mp: '0.98', seconds: 5, pins: '', keyframe_until: 0.9, role_input_mode: 'character', ...(ov.base || {}) },
    sampling: { preset: 'pika6', sampler: 'lcm', steps: 0, cfg: 1.0, shift: '', knots: PIKA_6STEP_KNOTS, dwd_adapter: '', spark_mode: 'on', spark_tau: null, spark_warmup: null, spark_min_rows: null, spark_reblock_reuse: 'on', ref_cache: 'off', step_cache: 'off', spectral: 'off', window_mode: 'auto', allow_variants: [], ...(ov.sampling || {}) },
    loras: { primary: 'auto_pika', primary_strength: 1.0, secondary: '', secondary_strength: 0.8, extra: [], ...(ov.loras || {}) },
    upscale: { latent: 'off', latent_enabled: true, latent_mode: 'split', latent_scale: 2.0, latent_denoise: 0.45, pixel: 'off', pixel_enabled: true, pixel_scale: 2.0, pixel_detail: 1.0, pixel_color_fix: 'lab', pixel_tile: 0, ...(ov.upscale || {}) },
    hardware: { vram_policy: 'auto', refiner_residency: 'auto', video_codec: 'auto', audio_mode: 'generate', metadata_mode: 'embed', preload_codecs: 'auto', ...(ov.hardware || {}) },
    bonus: { controlnet: 'off', refmod: false, inpaint: false, ...(ov.bonus || {}) },
  };
}

const _PW_SLOTS_META = [
  { key: 'base', num: '1', title: '生成方式', required: true, accent: '#3B82F6' },
  { key: 'sampling', num: '2', title: '速度与画质', required: true, accent: '#06B6D4' },
  { key: 'loras', num: '3', title: '风格滤镜', required: false, accent: '#8B5CF6' },
  { key: 'upscale', num: '4', title: '画面放大', required: false, accent: '#10B981' },
  { key: 'hardware', num: '5', title: '显存保护', required: true, accent: '#F59E0B' },
];

const _PW_CAT_GROUPS = {
  video: [
    { id: 'original', label: '🎯 原版配置', hint: '原生 25 步 + TeaCache，无二采无超分基准画质' },
    { id: 'cinema', label: '🎬 高清电影模式', hint: 'CZX 15 步招牌电影渐进流，二采 / 超分插件可选' },
    { id: 'mainstream', label: '★ 常用主力', hint: 'Pika 与 LightX2V 双主力，支持切换步数模型与挂插件' },
    { id: 'fast', label: '⚡ 快速抽卡验证', hint: 'AnyFlow / pi-H3 / 8G–12G 小显存稳跑，小显卡也可用' },
    { id: 'modes', label: '🎞️ 专场模式', hint: '多图人物锁脸（Ref2VA）与视频无缝续拍（Extend）' },
  ],
  swap: [
    { id: 'viggle_blend', label: '⚡ Viggle 换人', hint: '首帧融图锁第 0 帧最稳，或自由动作换人' },
    { id: 'ref2va', label: '👤 Ref2VA 直换', hint: '直接传角色照片，适合高清特写' },
    { id: 'lowvram', label: '🛡️ 小显存防爆', hint: '8G–12G 显存稳跑换人' },
  ],
  image: [
    { id: 'recommended', label: '★ 日常精图', hint: '2K 商业精图主力' },
    { id: 'cinema', label: '✨ 超分海报', hint: '出图后自动放大至超清海报' },
    { id: 'lowvram', label: '🛡️ 小显存生图', hint: '8G–12G 轻量不爆显存' },
  ],
};

const _PW_SAMPLING_PRESETS = [
  { id: 'native25', name: '原生 25步 + TeaCache', pill: '25步原版', sub: '免LoRA 原生精绘 · 默认开 TeaCache', steps: 25, sampler: 'euler', cfg: 1.0, shift: '', knots: '', dwd: '', lora: 'none', step_cache: 'tea', spark_mode: 'on', spark_tau: null, spark_warmup: null, spark_min_rows: null, window_mode: 'auto', badge: '25步' },
  { id: 'czx15', name: 'CZX 15步电影渐进流', pill: 'CZX 15步', sub: '15步渐进 Sigma + Spark 1.3 · 招牌画质', steps: 15, sampler: 'euler', cfg: 1.0, shift: '', knots: _PW_CZX15_KNOTS, dwd: '', lora: 'none', step_cache: 'off', spark_mode: 'on', spark_tau: 1.3, spark_warmup: 0.2, spark_min_rows: 12288, window_mode: 'auto', badge: '口碑' },
  { id: 'pika6', name: 'Pika Flex 6步主力', pill: '6步 Flex', sub: '6步 LCM 曲线 · 日常均衡省心', steps: 0, sampler: 'lcm', cfg: 1.0, shift: '', knots: PIKA_6STEP_KNOTS, dwd: '', lora: 'auto_pika', step_cache: 'off', spark_mode: 'on', spark_tau: null, spark_warmup: null, spark_min_rows: null, window_mode: 'auto', badge: '6步' },
  { id: 'pika8', name: 'Pika Flex 8步 HD', pill: '8步 HD', sub: '8步 Euler · 细节与动态加强', steps: 8, sampler: 'euler', cfg: 1.0, shift: '', knots: '', dwd: '', lora: 'auto_pika_8step', step_cache: 'off', spark_mode: 'on', spark_tau: null, spark_warmup: null, spark_min_rows: null, window_mode: 'auto', badge: '8步HD' },
  { id: 'lightx2v8', name: 'LightX2V 8步高动态', pill: '8步官方', sub: '8步 Euler · Shift 6/3 · 动作更稳', steps: 8, sampler: 'euler', cfg: 1.0, shift: '6/3', knots: '', dwd: '', lora: 'auto_lightx2v', step_cache: 'off', spark_mode: 'on', spark_tau: null, spark_warmup: null, spark_min_rows: null, window_mode: 'auto', badge: '8步' },
  { id: 'lightx2v4', name: 'LightX2V 4步极速', pill: '4步极速', sub: '4步 Euler · Shift 6/3 · Turbo 兼容档', steps: 4, sampler: 'euler', cfg: 1.0, shift: '6/3', knots: '', dwd: '', lora: 'auto_lightx2v_4step', step_cache: 'off', spark_mode: 'on', spark_tau: null, spark_warmup: null, spark_min_rows: null, window_mode: 'auto', badge: '4步' },
  { id: 'anyflow4', name: 'AnyFlow2 4步闪电', pill: '4步抽卡', sub: '4步 Euler · Shift 12/3 · 极速看构图', steps: 4, sampler: 'euler', cfg: 1.0, shift: '12/3', knots: '', dwd: '', lora: 'auto_anyflow2', step_cache: 'off', spark_mode: 'on', spark_tau: null, spark_warmup: null, spark_min_rows: null, window_mode: 'auto', badge: '4步' },
  { id: 'anyflow6', name: 'AnyFlow2 6步均衡', pill: '6步均衡', sub: '6步 Euler · Shift 12/3 · 细节更稳', steps: 6, sampler: 'euler', cfg: 1.0, shift: '12/3', knots: '', dwd: '', lora: 'auto_anyflow2', step_cache: 'off', spark_mode: 'on', spark_tau: null, spark_warmup: null, spark_min_rows: null, window_mode: 'auto', badge: '6步' },
  { id: 'anyflow8', name: 'AnyFlow2 8步细看', pill: '8步细看', sub: '8步 Euler · Shift 12/3 · 抽卡精挑', steps: 8, sampler: 'euler', cfg: 1.0, shift: '12/3', knots: '', dwd: '', lora: 'auto_anyflow2', step_cache: 'off', spark_mode: 'on', spark_tau: null, spark_warmup: null, spark_min_rows: null, window_mode: 'auto', badge: '8步' },
  { id: 'pih3_dwd', name: 'pi-H3 4步 DWD 秒出', pill: 'pi-H3 4步', sub: '绕过 3D VAE · 自动锁 INT8 单窗', steps: 4, sampler: 'piflow', cfg: 1.0, shift: '', knots: '', dwd: 'auto_pih3', lora: 'none', step_cache: 'off', spark_mode: 'on', spark_tau: null, spark_warmup: null, spark_min_rows: null, window_mode: 'off', badge: 'DWD' },
];

const _pwSmpById = id => _PW_SAMPLING_PRESETS.find(p => p.id === id);
const _pwSmpOv = id => { const p = _pwSmpById(id); return p ? { preset: p.id, sampler: p.sampler, steps: p.steps, cfg: p.cfg, shift: p.shift, knots: p.knots, dwd_adapter: p.dwd, spark_mode: p.spark_mode, spark_tau: p.spark_tau, spark_warmup: p.spark_warmup, spark_min_rows: p.spark_min_rows, step_cache: p.step_cache, window_mode: p.window_mode } : {}; };
const _pwVariantFamilyFor = id => (id === 'pika6' || id === 'pika8') ? ['pika6', 'pika8'] : ((id === 'lightx2v8' || id === 'lightx2v4') ? ['lightx2v8', 'lightx2v4'] : ((id === 'anyflow4' || id === 'anyflow6' || id === 'anyflow8') ? ['anyflow4', 'anyflow6', 'anyflow8'] : []));

const _PW_SCENE_CARDS = [
  { id: 'scene_native25', recipeId: 'builtin_native25_tea', targetTask: 'video', category: 'original', icon: '🎯', title: '原生 25步原版（TeaCache）', desc: '免加速 LoRA 基准无损画质，默认开启 TeaCache，不开二采与超分。', chips: ['25步原版', 'TeaCache'], recommendedVram: 24, tiers: ['blackwell_32g', 'high_24g'], slots: _pwMakeSlots({ base: { submode: 'standard', prefer_role: 'fl2va' }, sampling: { ..._pwSmpOv('native25'), allow_variants: [] }, loras: { primary: 'none' }, upscale: { latent: 'off', pixel: 'off' } }) },
  { id: 'scene_czx15', recipeId: 'builtin_czx15', targetTask: 'video', category: 'cinema', icon: '🎬', title: '高清电影模式 · CZX 15步', desc: '招牌 15 步电影渐进流，光影层次拉满，可按需勾选二采/超分。', chips: ['15步精绘', '招牌电影感'], recommendedVram: 24, tiers: ['blackwell_32g', 'high_24g'], slots: _pwMakeSlots({ base: { submode: 'standard', prefer_role: 'fl2va', mp: '0.5', seconds: 15 }, sampling: { ..._pwSmpOv('czx15'), allow_variants: [] }, loras: { primary: 'none' }, upscale: { latent: '3d_conv_v1', latent_enabled: false, pixel: 'relayvsr', pixel_enabled: false } }) },
  { id: 'scene_pika', recipeId: 'builtin_pika6', targetTask: 'video', category: 'mainstream', icon: '★', title: 'Pika 常用主力', desc: '日常出片最均衡，支持切换 6步 Flex / 8步 HD，二采/超分按需打钩。', chips: ['主力均衡', '可选插件'], recommendedVram: 12, tiers: ['mid_16g', 'high_24g', 'unknown'], variants: ['pika6', 'pika8'], slots: _pwMakeSlots({ base: { submode: 'standard' }, sampling: { ..._pwSmpOv('pika6'), allow_variants: ['pika6', 'pika8'] }, loras: { primary: 'auto_pika' }, upscale: { latent: '3d_conv_v1', latent_enabled: false, pixel: 'relayvsr', pixel_enabled: false } }) },
  { id: 'scene_lightx2v', recipeId: 'builtin_lightx2v8', targetTask: 'video', category: 'mainstream', icon: '🎥', title: 'LightX2V 常用主力（首尾帧）', desc: '官方首尾帧主力，大动作与运镜过渡更稳，可切换 8步 / 4步档位。', chips: ['首尾帧主力', '高动态'], recommendedVram: 16, tiers: ['blackwell_32g', 'mid_16g'], variants: ['lightx2v8', 'lightx2v4'], slots: _pwMakeSlots({ base: { submode: 'fl2va', prefer_role: 'fl2va' }, sampling: { ..._pwSmpOv('lightx2v8'), allow_variants: ['lightx2v8', 'lightx2v4'] }, loras: { primary: 'auto_lightx2v' }, upscale: { latent: '3d_conv_v1', latent_enabled: false, pixel: 'relayvsr', pixel_enabled: false } }) },
  { id: 'scene_anyflow', recipeId: 'builtin_anyflow2', targetTask: 'video', category: 'fast', icon: '⚡', title: 'AnyFlow 2.0 快速抽卡', desc: 'NVIDIA 连续轨极速试构图，单文件可切 4/6/8 步，小显卡也能快速验证。', chips: ['快速抽卡', '4/6/8步'], recommendedVram: 8, tiers: ['mid_16g', 'low_8_12g'], variants: ['anyflow4', 'anyflow6', 'anyflow8'], slots: _pwMakeSlots({ base: { submode: 'standard', mp: '0.5' }, sampling: { ..._pwSmpOv('anyflow4'), allow_variants: ['anyflow4', 'anyflow6', 'anyflow8'] }, loras: { primary: 'auto_anyflow2' }, upscale: { latent: 'off', pixel: 'off' } }) },
  { id: 'scene_pih3', recipeId: 'builtin_pih3_dwd', targetTask: 'video', category: 'fast', icon: '🚀', title: 'pi-H3 1.5 · 4步免解码秒出', desc: '绕过 3D VAE 直接出片，自动锁 INT8 底座 + 单次直出，秒看动作。', chips: ['4步免解码', 'INT8锁定'], recommendedVram: 12, tiers: [], slots: _pwMakeSlots({ base: { submode: 'standard', prefer_role: 'fl2va', dit_quant: 'int8', mp: '0.5' }, sampling: { ..._pwSmpOv('pih3_dwd'), allow_variants: [] }, loras: { primary: 'none' }, upscale: { latent: 'off', pixel: 'off' } }) },
  { id: 'scene_lowvram', recipeId: '', targetTask: 'video', category: 'fast', icon: '🛡️', title: '8G–12G 小显存稳跑流', desc: '自动开启低显存流式加载、内存卸载与分块保护，小卡也能安心出片。', chips: ['防爆保护', '小显存'], recommendedVram: 8, tiers: ['low_8_12g', 'unknown'], slots: _pwMakeSlots({ base: { submode: 'standard', mp: '0.5' }, sampling: { ..._pwSmpOv('pika6'), allow_variants: [] }, loras: { primary: 'auto_pika' }, upscale: { latent: 'off', pixel: 'off', pixel_tile: 512 }, hardware: { vram_policy: 'low_vram', refiner_residency: 'host', metadata_mode: 'sidecar', preload_codecs: 'off' } }) },
  { id: 'scene_multiref', recipeId: '', targetTask: 'video', category: 'modes', icon: '👤', title: '多图人物锁脸（Ref2VA）', desc: '必须上传至少 1 张人物参考图，自动锁定 Ref2VA 底座保一致。', chips: ['锁 Ref2VA', '必传参考图'], recommendedVram: 16, tiers: [], variants: ['pika6', 'lightx2v8', 'anyflow6'], slots: _pwMakeSlots({ base: { submode: 'multiref', prefer_role: 'ref2va' }, sampling: { ..._pwSmpOv('pika6'), allow_variants: ['pika6', 'lightx2v8', 'anyflow6'] }, loras: { primary: 'auto_pika' }, upscale: { latent: '3d_conv_v1', latent_enabled: false, pixel: 'relayvsr', pixel_enabled: false } }) },
  { id: 'scene_extend', recipeId: '', targetTask: 'video', category: 'modes', icon: '🎞️', title: '视频无缝续拍（Extend）', desc: '接着已有视频的动作惯性与声音继续往下拍，画幅自动跟随原视频。', chips: ['无缝续拍', '自动画幅'], recommendedVram: 12, tiers: [], variants: ['pika6', 'lightx2v8'], slots: _pwMakeSlots({ base: { submode: 'extend', prefer_role: 'fl2va', aspect: 'auto', mp: '0.98', seconds: 5 }, sampling: { ..._pwSmpOv('pika6'), allow_variants: ['pika6', 'lightx2v8'] }, loras: { primary: 'auto_pika' }, upscale: { latent: 'off', pixel: 'relayvsr', pixel_enabled: false } }) },
];

const _PW_EXTRA_TASK_CARDS = {
  swap: [
    { id: 'scene_swap_viggle_blend', targetTask: 'swap', category: 'viggle_blend', icon: '⚡', title: 'Viggle 首帧融图换人（推荐）', desc: '上传已融进原视频首帧的融图，自动锁定第 0 帧，换脸和光影最稳。', chips: ['首帧融图', '自动锁第0帧'], tiers: ['blackwell_32g', 'high_24g', 'mid_16g', 'unknown'], slots: _pwMakeSlots({ base: { target_task: 'swap', submode: 'viggle_swap', prefer_role: 'viggle_swap', role_input_mode: 'blended_frame', pins: '0', keyframe_until: 0.9, aspect: 'auto', mp: '0.57' }, loras: { primary: 'none' } }) },
    { id: 'scene_swap_viggle', targetTask: 'swap', category: 'viggle_blend', icon: '🏃', title: 'Viggle 自由换人（直接传角色照）', desc: '原生 6 步动作换人，直接传角色照即可，舞蹈跑跳动作贴合极稳。', chips: ['直接传角色照', '动作极稳'], tiers: [], slots: _pwMakeSlots({ base: { target_task: 'swap', submode: 'viggle_swap', prefer_role: 'viggle_swap', role_input_mode: 'character', pins: '', keyframe_until: 0.9, aspect: 'auto', mp: '0.57' }, loras: { primary: 'none' } }) },
    { id: 'scene_swap_ref2va', targetTask: 'swap', category: 'ref2va', icon: '👤', title: 'Ref2VA 高清锁脸换人', desc: '直接传角色照，五官还原度高，适合特写与高清短视频。', chips: ['Ref2VA', '0.98MP 高清'], tiers: [], slots: _pwMakeSlots({ base: { target_task: 'swap', submode: 'ref2va', prefer_role: 'ref2va', aspect: 'auto', mp: '0.98' } }) },
    { id: 'scene_swap_low', targetTask: 'swap', category: 'lowvram', icon: '🛡️', title: '8G–12G 小显存稳跑换人', desc: '自动开启低显存防爆保护，小显存笔记本也能稳跑换人。', chips: ['防爆保护', '小显存'], tiers: ['low_8_12g'], slots: _pwMakeSlots({ base: { target_task: 'swap', submode: 'ref2va', prefer_role: 'ref2va', aspect: 'auto', mp: '0.5' }, hardware: { vram_policy: 'low_vram', refiner_residency: 'host', metadata_mode: 'sidecar' } }) },
  ],
  image: [
    { id: 'scene_img_2k', targetTask: 'image', category: 'recommended', icon: '🖼️', title: 'H3-Image 2K 商业精图', desc: '原生 6 步出 4MP 精图，兼顾皮肤细节、构图光影与中文排版。', chips: ['6步精图', '4MP 清晰'], tiers: ['blackwell_32g', 'high_24g', 'mid_16g', 'unknown'], slots: _pwMakeSlots({ base: { target_task: 'image', submode: 'standard', prefer_role: 'image', aspect: '9:16', mp: '4mp' }, sampling: { preset: 'image_native', sampler: 'auto', steps: 6, knots: '' }, loras: { primary: 'none' }, hardware: { audio_mode: 'none' } }) },
    { id: 'scene_img_4k', targetTask: 'image', category: 'cinema', icon: '✨', title: 'H3-Image 4K 超分海报', desc: '出图后自动接 RelayVSR ×2 放大，直出超清海报（可取消勾选超分）。', chips: ['自动超分', '超清海报'], tiers: ['blackwell_32g', 'high_24g'], slots: _pwMakeSlots({ base: { target_task: 'image', submode: 'standard', prefer_role: 'image', aspect: '9:16', mp: '4mp' }, sampling: { preset: 'image_native', sampler: 'auto', steps: 6, knots: '' }, loras: { primary: 'none' }, upscale: { pixel: 'relayvsr', pixel_enabled: true, pixel_scale: 2.0 }, hardware: { audio_mode: 'none' } }) },
    { id: 'scene_img_low', targetTask: 'image', category: 'lowvram', icon: '🛡️', title: '8G–12G 轻量极速生图', desc: '轻量 2MP 高清 + 低显存防爆保护，几秒一张不爆显存。', chips: ['防爆保护', '小显存'], tiers: ['low_8_12g', 'unknown'], slots: _pwMakeSlots({ base: { target_task: 'image', submode: 'standard', prefer_role: 'image', aspect: '9:16', mp: '2mp' }, sampling: { preset: 'image_native', sampler: 'auto', steps: 6, knots: '' }, loras: { primary: 'none' }, hardware: { vram_policy: 'low_vram', refiner_residency: 'host', audio_mode: 'none', metadata_mode: 'sidecar' } }) },
  ],
};

const _pwState = {
  open: false, view: 'list', listFilter: 'video', listSubFilter: 'all', editorMode: 'new', newTaskPicked: true, editorTitle: '',
  returnMode: 'beginner', selectedSlot: 'base', bonusOpen: false,
  advOpen: { base: false, sampling: false, loras: false, upscale: false, hardware: false },
  activeSceneId: 'scene_pika', activeSavedId: '', guardNotices: [], snapSlot: '', cardOverrides: {},
  previewPlan: null, previewLoading: false, previewTimer: null, previewSeq: 0, previewAbort: null,
  saveEditId: '', pendingOrigin: 'workshop', importDraft: null, importTargetTask: 'video', slots: _pwMakeSlots(),
};

function _pwClone(obj) { return JSON.parse(JSON.stringify(obj || {})); }
function _pwGetI18n() { return typeof I18n !== 'undefined' ? I18n : globalThis.I18n; }
function _pwGetStorage(k) { try { return typeof localStorage !== 'undefined' ? localStorage.getItem(k) : null; } catch { return null; } }
function _pwSetStorage(k, v) { try { if (typeof localStorage !== 'undefined') { v ? localStorage.setItem(k, v) : localStorage.removeItem(k); } } catch {} }
function _pwGetStatus() { return store.appStatus || globalThis.appStatus || null; }
function _pwGetRecipes() { return store.recipes || globalThis.recipes || []; }
function _pwOpts(pairs, cur) { return pairs.map(([v, l]) => `<option value="${esc(v)}"${String(cur) === String(v) ? ' selected' : ''}>${esc(l)}</option>`).join(''); }
function _pwField(lbl, inner) { return `<div class="pw-knob-field"><label>${lbl}</label>${inner}</div>`; }

export function pwPluginInfo(slotsObj) {
  const s = slotsObj || _pwState.slots;
  const t = s?.base?.target_task || 'video';
  const lm = t !== 'image' && s?.upscale?.latent && s.upscale.latent !== 'off' ? s.upscale.latent : '';
  const pm = s?.upscale?.pixel && s.upscale.pixel !== 'off' ? s.upscale.pixel : '';
  const latentLabel = lm === 'lms_v01' ? 'LMS v0.1' : (lm === 'taomate_refvsr' ? 'TaoMate 2K' : (lm ? '3D-Conv' : ''));
  const pixelLabel = pm === 'relayvsr-x4' ? 'RelayVSR ×4' : (pm === 'seedvr2-3b' ? 'SeedVR2 3B' : (pm === 'seedvr2-7b' ? 'SeedVR2 7B' : (pm ? 'RelayVSR ×2' : '')));
  const avRaw = t === 'video' && Array.isArray(s?.sampling?.allow_variants) ? s.sampling.allow_variants : [];
  const allowVariants = avRaw.length > 1 ? avRaw.map(id => { const p = _pwSmpById(id); return p ? { id: p.id, pill: p.pill || p.badge, name: p.name } : null; }).filter(Boolean) : [];
  return {
    latentMounted: !!lm, latentActive: !!lm && s?.upscale?.latent_enabled !== false, latentModel: lm, latentLabel,
    pixelMounted: !!pm, pixelActive: !!pm && s?.upscale?.pixel_enabled !== false, pixelModel: pm, pixelLabel,
    isRefLocked: t === 'video' && s?.base?.submode === 'multiref', allowVariants,
  };
}

export function pwApplyVariantToPreset(presetObj, variantId) {
  if (!presetObj || !variantId) return presetObj;
  const pr = _pwSmpById(variantId);
  if (!pr) return presetObj;
  const slots = _pwMakeSlots(_pwClone(presetObj.slots || {}));
  const keepAv = Array.isArray(slots.sampling.allow_variants) ? [...slots.sampling.allow_variants] : [];
  const keepSparkOff = slots.sampling.spark_mode === 'off';
  const keepSrr = slots.sampling.spark_reblock_reuse || 'on';
  const keepRc = slots.sampling.ref_cache || 'off';
  Object.assign(slots.sampling, _pwSmpOv(pr.id), { allow_variants: keepAv, spark_reblock_reuse: keepSrr, ref_cache: keepRc, ...(keepSparkOff ? { spark_mode: 'off' } : {}) });
  slots.loras.primary = pr.lora; slots.loras.primary_strength = 1.0;
  _pwEnforceFoolproofing(slots);
  const compiled = _pwCompileToV2Payload(slots);
  return { ...presetObj, slots: compiled.slots, params: compiled.params, required_models: compiled.required_models };
}

function _pwResolveCardSlots(item) {
  const sl = _pwMakeSlots(_pwClone(item.slots || {}));
  const ov = _pwState.cardOverrides[item.id];
  if (!ov) return sl;
  if (ov.variantId && Array.isArray(item.variants) && item.variants.includes(ov.variantId)) {
    const pr = _pwSmpById(ov.variantId);
    if (pr) { Object.assign(sl.sampling, _pwSmpOv(pr.id)); sl.loras.primary = pr.lora; sl.loras.primary_strength = 1.0; }
  }
  if (typeof ov.latentOn === 'boolean' && sl.upscale.latent && sl.upscale.latent !== 'off') sl.upscale.latent_enabled = ov.latentOn;
  if (typeof ov.pixelOn === 'boolean' && sl.upscale.pixel && sl.upscale.pixel !== 'off') sl.upscale.pixel_enabled = ov.pixelOn;
  return sl;
}

function _pwDetectGpuTier() {
  const st = _pwGetStatus();
  const doc = st?.env?.doctor || {};
  const gpus = Array.isArray(st?.gpus) ? st.gpus : [];
  const cfg = st?.config || {};
  const gpuName = String(doc.gpu_name || gpus[0]?.name || '').trim();
  const vram = Number(doc.vram_total_gb || gpus[0]?.vram_total_gb || 0);
  const cc = Number(doc.gpu_cc || gpus[0]?.cc || 0);
  if (vram >= 22 && cc >= 120) return { tier: 'blackwell_32g', badge: `${gpuName || 'RTX 50系'} ${Math.round(vram)}GB · Blackwell 满血档`, shortHint: 'NVFP4 + 15步电影流与二采超分均可畅跑', vram, cc };
  if (vram >= 20) return { tier: 'high_24g', badge: `${gpuName || '旗舰卡'} ${Math.round(vram)}GB · 高画质主力档`, shortHint: '推荐 15步电影流或 6步/8步高清主力', vram, cc };
  if (vram > 13.5) return { tier: 'mid_16g', badge: `${gpuName || '主流独显'} ${Math.round(vram)}GB · 甜点均衡档`, shortHint: '推荐 Pika / LightX2V 常用主力或 AnyFlow 快速抽卡', vram, cc };
  if (vram > 0 || cfg.vram_policy === 'low_vram') return { tier: 'low_8_12g', badge: `${gpuName || '小显存显卡'} ${vram > 0 ? Math.round(vram) + 'GB' : '8-12G'} · 防爆稳跑档`, shortHint: '已自动优先推荐小显存稳跑与 AnyFlow 快速抽卡方案', vram: vram || 8, cc };
  return { tier: 'unknown', badge: '本机硬件体检就绪 · 均衡推荐模式', shortHint: '支持 8G–32G 全系列显卡自动匹配安全参数', vram: 12, cc: 0 };
}

function _pwCatalogInstalled(id) {
  const item = (_pwGetStatus()?.models?.catalog || []).find(x => x.id === id);
  return item ? !!item.installed : null;
}

function _pwCheckSlotMissing(slotKey, customSlots = null) {
  const m = _pwGetStatus()?.models;
  if (!m) return null;
  const s = customSlots || _pwState.slots;
  const pi = pwPluginInfo(s);
  const t = s.base.target_task || 'video';
  if (slotKey === 'base') {
    const dits = m.available_dit || [];
    if (t === 'image' && !dits.length) return { pkgId: 'dit_image_int4', label: '未检测到生图底模 · 点此去模型管家补齐' };
    if (t === 'swap' && (s.base.submode === 'viggle_swap' || s.base.submode === 'viggle_edit')) {
      const role = s.base.submode === 'viggle_edit' ? 'remake_edit' : 'remake_swap';
      if (!dits.some(d => d.role === role)) return { pkgId: role === 'remake_edit' ? 'dit_viggle_remake_edit_int4' : 'dit_viggle_remake_swap_int4', label: '未下载 Viggle 底模 · 点此去模型管家补齐' };
    } else if (pi.isRefLocked && !dits.some(d => d.role === 'ref2va' || d.role === 'general')) {
      return { pkgId: 'dit_ref2va_int4', label: '未检测到 Ref2VA 锁脸底模 · 点此去模型管家补齐' };
    } else if (t !== 'image' && !dits.some(d => d.role !== 'image')) return { pkgId: 'dit_fl2va_int4', label: '未检测到视频主底座 · 点此去模型管家补齐' };
  }
  if (slotKey === 'sampling' && s.sampling.dwd_adapter === 'auto_pih3' && !(m.available_dwd_adapters || []).length) {
    return { pkgId: 'adapter_pih3_4step_dwd', label: '缺少 pi-H3 DWD 权重 · 点此去模型管家补齐' };
  }
  if (slotKey === 'loras') {
    const loras = m.available_loras || [];
    const p = s.loras.primary || 'none';
    const wantRef = pi.isRefLocked || s.base.prefer_role === 'ref2va';
    if (p === 'auto_lightx2v' && !loras.some(l => l.filename.toLowerCase().includes('fl2v_turbo_8step') || l.filename.toLowerCase().includes('ref2v_turbo_8step'))) return { pkgId: 'lora_lightx2v_fl2va_8step', label: '未下载 LightX2V 8步 LoRA · 去补齐' };
    if (p === 'auto_lightx2v_4step' && !loras.some(l => l.filename.toLowerCase().includes('4step') && (l.filename.toLowerCase().includes('lightx2v') || l.filename.toLowerCase().includes('turbo')))) return { pkgId: 'lora_lightx2v_fl2va_8step', label: '未下载 LightX2V 4步 LoRA · 去补齐' };
    if (p === 'auto_anyflow2' && !loras.some(l => l.filename.toLowerCase().includes('anyflow'))) return { pkgId: wantRef ? 'lora_anyflow2_ref2va_4step' : 'lora_anyflow2_t2va_4step', label: '未下载 AnyFlow2 LoRA · 去补齐' };
    if (p === 'auto_pika_8step' && !loras.some(l => l.filename.toLowerCase().includes('pika') && l.filename.toLowerCase().includes('8step'))) return { pkgId: wantRef ? 'lora_pika_ref2va_6step' : 'lora_pika_fl2va_6step', label: '未下载 Pika 8步 HD LoRA · 去补齐' };
    if (p === 'auto_pika' && !loras.some(l => l.filename.toLowerCase().includes('pika'))) return { pkgId: wantRef ? 'lora_pika_ref2va_6step' : 'lora_pika_fl2va_6step', label: '未下载 Pika 6步 LoRA · 去补齐' };
  }
  if (slotKey === 'upscale') {
    const lus = m.available_latent_upscalers || [];
    if (pi.latentActive && pi.latentModel === '3d_conv_v1' && !lus.some(u => u.variant === '3d_conv_v1' || String(u.filename || '').toLowerCase().includes('3d_conv'))) return { pkgId: 'latent_upscaler_3d_conv', label: '未下载 3D-Conv 二采模型 · 去补齐' };
    if (pi.latentActive && pi.latentModel === 'lms_v01' && !lus.some(u => u.variant === 'lms_v01' || String(u.filename || '').toLowerCase().includes('lms'))) return { pkgId: 'latent_upscaler_lms_v01', label: '未下载 LMS v0.1 二采模型 · 去补齐' };
    if (pi.latentActive && pi.latentModel === 'taomate_refvsr' && !lus.some(u => u.variant === 'taomate_refvsr' || String(u.filename || '').toLowerCase().includes('taomate'))) return { pkgId: 'latent_upscaler_taomate_refvsr', label: '未下载 TaoMate-RefVSR 模型 · 去补齐' };
    const pxPkg = pi.pixelActive ? { relayvsr: 'relayvsr_x2_dit', 'relayvsr-x4': 'relayvsr_x4_dit', 'seedvr2-3b': 'seedvr2_3b_dit', 'seedvr2-7b': 'seedvr2_7b_sharp_dit' }[pi.pixelModel] : '';
    if (pxPkg && _pwCatalogInstalled(pxPkg) === false) return { pkgId: pxPkg, label: `未下载 ${pi.pixelModel} · 去模型管家补齐` };
  }
  return null;
}

function _pwCollectRequiredModels(slotsObj) {
  const s = slotsObj || _pwState.slots;
  const pi = pwPluginInfo(s);
  const req = [];
  const push = v => { if (v && !req.includes(v)) req.push(v); };
  if (s.base.checkpoint && s.base.checkpoint !== 'auto') push(s.base.checkpoint);
  if (s.sampling.dwd_adapter === 'auto_pih3') push('adapter_pih3_4step_dwd');
  const loraMap = { auto_lightx2v: 'lora_lightx2v_fl2va_8step', auto_lightx2v_4step: 'lora_lightx2v_fl2va_8step', auto_anyflow2: pi.isRefLocked ? 'lora_anyflow2_ref2va_4step' : 'lora_anyflow2_t2va_4step', auto_pika: pi.isRefLocked ? 'lora_pika_ref2va_6step' : 'lora_pika_fl2va_6step', auto_pika_8step: pi.isRefLocked ? 'lora_pika_ref2va_6step' : 'lora_pika_fl2va_6step' };
  if (s.loras.primary && s.loras.primary !== 'none') push(loraMap[s.loras.primary] || s.loras.primary);
  if (s.loras.secondary) push(s.loras.secondary);
  (s.loras.extra || []).forEach(x => { if (x && x.file) push(x.file); });
  if (pi.latentActive && pi.latentModel === '3d_conv_v1') push('latent_upscaler_3d_conv');
  if (pi.latentActive && pi.latentModel === 'lms_v01') push('latent_upscaler_lms_v01');
  if (pi.latentActive && pi.latentModel === 'taomate_refvsr') push('latent_upscaler_taomate_refvsr');
  const pxPkg = pi.pixelActive ? { relayvsr: 'relayvsr_x2_dit', 'relayvsr-x4': 'relayvsr_x4_dit', 'seedvr2-3b': 'seedvr2_3b_dit', 'seedvr2-7b': 'seedvr2_7b_sharp_dit' }[pi.pixelModel] : '';
  if (pxPkg) push(pxPkg);
  if (s.bonus.controlnet && s.bonus.controlnet !== 'off') push('controlnet_union_v2_int8');
  return req;
}

function _pwCheckPresetMissing(presetObj) {
  if (!presetObj) return null;
  const sl = presetObj.slots?.base ? _pwMakeSlots(presetObj.slots) : null;
  const miss = _pwCountMissingModels(sl || _pwMakeSlots(), presetObj);
  if (!sl && !miss.first) return null;
  if (!sl) return miss.first;
  return miss.first ? { pkgId: miss.first.pkgId, label: miss.first.label.includes('点此') ? miss.first.label : `${miss.first.label} · 点此去模型管家补齐` } : null;
}

function _pwEnforceFoolproofing(targetSlots = null) {
  const s = targetSlots || _pwState.slots;
  const notices = [];
  const t = s.base.target_task || 'video';
  if (t === 'image') {
    if (s.upscale.latent && s.upscale.latent !== 'off') { s.upscale.latent = 'off'; s.upscale.latent_enabled = false; notices.push('超清生图模式不需要视频潜空间二采，已自动关闭二采仅保留像素超分。'); }
    if (s.sampling.dwd_adapter) { s.sampling.dwd_adapter = ''; s.sampling.preset = 'image_native'; s.sampling.sampler = 'auto'; s.sampling.steps = 6; }
  }
  if (t === 'swap' && (s.base.submode === 'viggle_swap' || s.base.submode === 'viggle_edit')) {
    if ((s.loras.primary && s.loras.primary !== 'none') || s.loras.secondary || (s.loras.extra || []).length) { s.loras.primary = 'none'; s.loras.secondary = ''; s.loras.extra = []; notices.push('Viggle Remake 底座自带 6 步架构，不支持外挂视频加速 LoRA，已自动清空槽 ③ 防止冲突。'); }
    s.sampling.dwd_adapter = '';
  }
  if (t === 'video' && s.sampling.dwd_adapter === 'auto_pih3') {
    s.base.dit_quant = 'int8'; s.sampling.sampler = 'piflow'; s.sampling.steps = 4; s.sampling.window_mode = 'off';
    s.loras.primary = 'none'; s.loras.secondary = ''; s.loras.extra = [];
    if (s.base.submode === 'multiref') { s.base.submode = 'standard'; s.base.prefer_role = 'fl2va'; notices.push('pi-H3 4步 DWD 仅支持 FL2VA 底座，已切回文生/单图模式。'); }
    else notices.push('已开启 pi-H3 4步 DWD 免解码秒出：自动锁定 INT8 底座 + 单次直出，并禁用外挂 LoRA 防止花屏。');
  }
  if (t === 'video' && s.base.submode === 'extend') {
    if (s.upscale.latent && s.upscale.latent !== 'off' && s.upscale.latent_enabled !== false) { s.upscale.latent_enabled = false; notices.push('视频无缝续拍与默认潜空间二采互斥，已自动关闭二采（像素超分仍可用）。'); }
  }
  if (t === 'video' && s.base.submode === 'multiref' && s.sampling.dwd_adapter !== 'auto_pih3') {
    s.base.prefer_role = 'ref2va';
    const dits = _pwGetStatus()?.models?.available_dit || [];
    const ck = String(s.base.checkpoint || 'auto');
    if (ck !== 'auto') {
      const hit = dits.find(d => d.filename === ck);
      const bad = hit ? !['ref2va', 'general'].includes(hit.role) : /(fl2va|image|viggle|remake)/i.test(ck);
      if (bad) { s.base.checkpoint = 'auto'; notices.push('多图参考 / 锁脸模式已锁定为支持 Ref2VA 的底座模型。'); }
    }
  }
  if (Number(s.sampling.cfg || 1) > 1.0 && s.sampling.window_mode === 'auto' && t !== 'image') {
    s.sampling.window_mode = 'off';
    notices.push('CFG > 1.0 要求单次直出不切滑窗，已自动将分窗模式调整为单次直出。');
  }
  if (t === 'swap' && s.base.submode === 'viggle_swap' && s.base.role_input_mode === 'blended_frame' && !s.base.pins) s.base.pins = '0';
  if (!targetSlots) _pwState.guardNotices = notices;
  return notices;
}

function _pwInferCategory(item) {
  const t = item?.target_task || item?.targetTask || item?.slots?.base?.target_task || 'video';
  if (item?.category) {
    const c = String(item.category);
    if (t === 'video' && c === 'recommended') return 'mainstream';
    if (t === 'video' && c === 'special') return 'fast';
    if (t === 'video' && c === 'extend') return 'modes';
    return c;
  }
  const tags = Array.isArray(item?.scene_tags) ? item.scene_tags.join(' ').toLowerCase() : '';
  const name = String(item?.name || item?.title || '').toLowerCase();
  const p = item?.params || {};
  const sl = item?.slots || {};
  if (t === 'swap') {
    if (p.vram_policy === 'low_vram' || sl.hardware?.vram_policy === 'low_vram' || tags.includes('小显存')) return 'lowvram';
    if ((p.swap_engine || sl.base?.submode) === 'viggle_swap' || (p.swap_engine || sl.base?.submode) === 'viggle_edit') return 'viggle_blend';
    return 'ref2va';
  }
  if (t === 'image') {
    if (p.vram_policy === 'low_vram' || sl.hardware?.vram_policy === 'low_vram' || tags.includes('小显存')) return 'lowvram';
    if ((p.upscaler && p.upscaler !== 'off') || (sl.upscale?.pixel && sl.upscale.pixel !== 'off')) return 'cinema';
    return 'recommended';
  }
  if ((p.video_submode || sl.base?.submode) === 'extend' || (p.video_submode || sl.base?.submode) === 'multiref' || name.includes('续拍') || name.includes('extend') || name.includes('锁脸')) return 'modes';
  if ((Number(p.steps || sl.sampling?.steps) >= 20 && (!p.lora || p.lora === 'none')) || sl.sampling?.preset === 'native25' || name.includes('原版') || name.includes('25步')) return 'original';
  if (tags.includes('电影') || tags.includes('15步') || name.includes('电影') || name.includes('czx') || Number(p.steps || sl.sampling?.steps) >= 12 || sl.sampling?.preset === 'czx15') return 'cinema';
  if (p.vram_policy === 'low_vram' || sl.hardware?.vram_policy === 'low_vram' || p.dwd_adapter === 'auto_pih3' || sl.sampling?.dwd_adapter === 'auto_pih3' || tags.includes('小显存') || tags.includes('抽卡') || name.includes('anyflow') || name.includes('pi-h3') || sl.sampling?.preset?.startsWith?.('anyflow') || (Number(p.steps || sl.sampling?.steps) > 0 && Number(p.steps || sl.sampling?.steps) <= 4)) return 'fast';
  return 'mainstream';
}

function _pwIsSlotMounted(slotKey) {
  const s = _pwState.slots;
  if (slotKey === 'base' || slotKey === 'sampling' || slotKey === 'hardware') return true;
  if (slotKey === 'loras') return !!(s.loras.primary && s.loras.primary !== 'none') || !!s.loras.secondary || (s.loras.extra || []).some(x => x && x.file);
  if (slotKey === 'upscale') { const pi = pwPluginInfo(s); return pi.latentActive || pi.pixelActive; }
  return false;
}

function _pwSlotSummary(slotKey, customSlots = null) {
  const s = customSlots || _pwState.slots;
  const t = s.base.target_task || 'video';
  if (slotKey === 'base') {
    const subMap = {
      video: { fl2va: '首尾帧控制', standard: '文生 / 单图', multiref: '多图人物锁脸', inpaint: '局部重绘', extend: '无缝续拍' },
      image: { standard: '原生超清生图', inpaint: '局部重绘修图' },
      swap:  { ref2va: 'Ref2VA 直换', viggle_swap: s.base.role_input_mode === 'blended_frame' ? 'Viggle 融图换人' : 'Viggle 自由换人', viggle_edit: 'Viggle 视频编辑' },
    };
    return {
      main: subMap[t]?.[s.base.submode] || s.base.submode,
      sub: pwPluginInfo(s).isRefLocked ? '已锁定 Ref2VA 锁脸底模' : (t === 'swap' && s.base.submode === 'viggle_swap' && s.base.role_input_mode === 'blended_frame' ? '自动锁定第 0 帧' : (s.base.checkpoint && s.base.checkpoint !== 'auto' ? '已指定自定义底模' : '自动匹配最佳模型')),
      chips: [s.base.aspect === 'auto' ? '自动画幅' : (s.base.aspect || '16:9'), ...(t !== 'image' ? [`${s.base.seconds || 5} 秒`] : [String(s.base.mp || '4mp').toUpperCase()])],
    };
  }
  if (slotKey === 'sampling') {
    const aqTag = (s.base.attn_quant && s.base.attn_quant !== 'auto') ? [`Attn:${String(s.base.attn_quant).toUpperCase()}`] : [];
    if (t === 'image') {
      const stp = Number(s.sampling.steps) || 6;
      return { main: `${stp} 步精绘`, sub: '画质与速度已自动匹配', chips: [`${stp} 步`, ...aqTag] };
    }
    const pr = _PW_SAMPLING_PRESETS.find(p => p.id === s.sampling.preset);
    const stepLbl = s.sampling.knots ? `${Math.max(1, s.sampling.knots.split(',').length - 1)} 步` : `${s.sampling.steps || 6} 步`;
    const spkTag = s.sampling.spark_mode === 'off' ? 'Dense全量' : (s.sampling.spark_mode === 'auto' ? 'Spark自动' : 'Spark稀疏');
    return {
      main: pr ? pr.name : `${stepLbl} 自定义速度`,
      sub: s.sampling.spark_mode === 'off' ? '已关稀疏注意力（抗油腻更细腻）' : (s.sampling.preset === 'czx15' ? '招牌电影光影质感' : (s.sampling.preset === 'anyflow4' ? '极速预览构图动作' : '日常稳定出片')),
      chips: [stepLbl, spkTag, ...aqTag],
    };
  }
  if (slotKey === 'loras') {
    const mounted = !!(s.loras.primary && s.loras.primary !== 'none') || !!s.loras.secondary || (s.loras.extra || []).some(x => x && x.file);
    if (!mounted) return { main: '未开启 · 跳过此步', sub: '可选叠加风格或加速滤镜', chips: [] };
    const pMap = { auto_lightx2v: 'LightX2V 8步加速', auto_lightx2v_4step: 'LightX2V 4步极速', auto_anyflow2: 'AnyFlow2 加速', auto_pika: 'Pika 6步加速', auto_pika_8step: 'Pika 8步 HD', auto: '自动匹配加速' };
    const extraCnt = (s.loras.extra || []).filter(x => x && x.file).length + (s.loras.secondary ? 1 : 0);
    return {
      main: s.loras.primary && s.loras.primary !== 'none' ? (pMap[s.loras.primary] || s.loras.primary) : '已叠加风格滤镜',
      sub: extraCnt ? `另外叠加了 ${extraCnt} 个滤镜` : '可继续叠加画风滤镜',
      chips: [`强度 ${Number(s.loras.primary_strength ?? 1.0).toFixed(1)}`],
    };
  }
  if (slotKey === 'upscale') {
    const pi = pwPluginInfo(s);
    if (!pi.latentActive && !pi.pixelActive) {
      if (pi.latentMounted || pi.pixelMounted) return { main: '已挂载 · 默认关', sub: `已备 ${[pi.latentMounted ? '二采' : '', pi.pixelMounted ? '超分' : ''].filter(Boolean).join('/')}，小白按需打钩`, chips: ['可选插件'] };
      return { main: '未开启 · 基础画质', sub: '需要更清晰时点此打开放大', chips: [] };
    }
    const parts = [];
    if (pi.latentActive) parts.push(`${pi.latentLabel} ${s.upscale.latent_scale || 2}×`);
    if (pi.pixelActive) parts.push(pi.pixelLabel);
    return { main: parts.join(' + '), sub: '生成后自动高清放大', chips: s.upscale.pixel_tile > 0 ? ['分块防爆'] : ['自动整帧'] };
  }
  const vpMap = { auto: '自动保护', low_vram: '小显存防爆', quality: '画质优先', speed: '速度优先' };
  const audMap = { generate: '带原生声音', forced: '保留原声', none: '静音省显存' };
  return {
    main: vpMap[s.hardware.vram_policy] || '自动保护',
    sub: t === 'image' ? '自动保护显存不崩' : audMap[s.hardware.audio_mode] || '带原生声音',
    chips: [s.hardware.refiner_residency === 'host' ? '省显存模式' : '常规模式'],
  };
}

function _pwCompileToV2Payload(customSlots = null) {
  const s = customSlots || _pwState.slots;
  const pi = pwPluginInfo(s);
  const t = s.base.target_task || 'video';
  const params = {
    prefer_role: pi.isRefLocked ? 'ref2va' : (s.base.prefer_role || (s.base.submode === 'multiref' ? 'ref2va' : 'fl2va')),
    checkpoint: s.base.checkpoint || 'auto', dit_quant: s.base.dit_quant || 'auto',
    attn_quant: s.base.attn_quant || 'auto', vae_dec_quant: s.base.vae_dec_quant || 'int8',
    aspect: s.base.aspect || (t === 'image' ? '9:16' : '16:9'),
    lora: s.loras.primary || 'none', lora_strength: Number(s.loras.primary_strength ?? 1.0),
    lora2: s.loras.secondary || '', lora2_strength: Number(s.loras.secondary_strength ?? 0.8),
    extra_loras: (s.loras.extra || []).filter(x => x && x.file).map(x => ({ file: x.file, strength: Number(x.strength ?? 0.8), mode: x.mode || 'auto' })),
    dwd_adapter: s.sampling.dwd_adapter || '', sampler: s.sampling.sampler || 'auto',
    steps: Number(s.sampling.steps ?? 0), cfg: Number(s.sampling.cfg ?? 1.0),
    shift: s.sampling.shift || '', knots: s.sampling.knots || '',
    spark_mode: s.sampling.spark_mode || 'on', spark_tau: s.sampling.spark_tau ?? null,
    spark_warmup: s.sampling.spark_warmup ?? null, spark_min_rows: s.sampling.spark_min_rows ?? null,
    spark_reblock_reuse: s.sampling.spark_reblock_reuse || 'on', ref_cache: s.sampling.ref_cache || 'off',
    step_cache: s.sampling.step_cache || 'off', spectral: s.sampling.spectral || 'off',
    window_mode: s.sampling.window_mode || 'auto',
    latent_upscaler: pi.latentActive ? pi.latentModel : 'off',
    latent_upscaler_mode: s.upscale.latent_mode || 'split', latent_upscaler_scale: Number(s.upscale.latent_scale || 2.0),
    latent_upscaler_denoise: Number(s.upscale.latent_denoise ?? 0.45),
    upscaler: pi.pixelActive ? pi.pixelModel : 'off', upscaler_scale: Number(s.upscale.pixel_scale || 2.0),
    upscaler_detail: Number(s.upscale.pixel_detail ?? 1.0), upscaler_color_fix: s.upscale.pixel_color_fix || 'lab',
    upscaler_tile: Number(s.upscale.pixel_tile || 0),
    vram_policy: s.hardware.vram_policy || 'auto', refiner_residency: s.hardware.refiner_residency || 'auto',
    video_codec: s.hardware.video_codec || 'auto', audio_mode: s.hardware.audio_mode || 'generate',
    metadata_mode: s.hardware.metadata_mode || 'embed', preload_codecs: s.hardware.preload_codecs || 'auto',
    controlnet: t === 'image' ? 'off' : (s.bonus.controlnet || 'off'),
  };
  if (t === 'video') { params.video_submode = s.base.submode || 'standard'; params.mp = s.base.mp || '0.98'; params.seconds = Number(s.base.seconds) || 5; }
  else if (t === 'image') { params.image_submode = s.base.submode || 'standard'; params.megapixels = s.base.mp || '4mp'; }
  else {
    params.swap_engine = s.base.submode || 'ref2va'; params.mp = s.base.mp || '0.98';
    params.pins = String(s.base.pins || ''); params.keyframe_until = Number(s.base.keyframe_until ?? 0.9);
    params.role_input_mode = s.base.role_input_mode || 'character';
  }
  let recVram = 12;
  if (s.hardware.vram_policy === 'low_vram') recVram = 8;
  else if (pi.pixelActive && pi.pixelModel === 'seedvr2-7b' || s.sampling.preset === 'czx15' || s.sampling.preset === 'native25') recVram = 24;
  else if (pi.latentActive || pi.pixelActive || s.base.mp === '1.5' || s.base.mp === '2.0') recVram = 16;
  return { schema_version: 2, target_task: t, recommended_vram_gb: recVram, required_models: _pwCollectRequiredModels(s), slots: _pwClone(s), params };
}

function _pwSlotsFromRecipe(recipe) {
  if (!recipe || typeof recipe !== 'object') return _pwMakeSlots();
  if (recipe.slots && typeof recipe.slots === 'object' && recipe.slots.base) return _pwMakeSlots(recipe.slots);
  const p = recipe.params || {};
  const t = ['video', 'image', 'swap'].includes(recipe.target_task) ? recipe.target_task : (p.prefer_role === 'image' ? 'image' : 'video');
  const sub = t === 'image' ? (p.image_submode || 'standard') : (t === 'swap' ? (p.swap_engine || 'ref2va') : (p.video_submode || (p.prefer_role === 'fl2va' ? 'fl2va' : (p.prefer_role === 'ref2va' ? 'multiref' : 'standard'))));
  let preset = 'custom';
  if (p.dwd_adapter === 'auto_pih3') preset = 'pih3_dwd';
  else if (p.knots === _PW_CZX15_KNOTS || recipe.id === 'builtin_czx15') preset = 'czx15';
  else if (p.lora === 'auto_lightx2v_4step') preset = 'lightx2v4';
  else if (p.lora === 'auto_lightx2v') preset = 'lightx2v8';
  else if (p.lora === 'auto_anyflow2') preset = Number(p.steps) >= 8 ? 'anyflow8' : (Number(p.steps) >= 6 ? 'anyflow6' : 'anyflow4');
  else if (p.lora === 'auto_pika_8step') preset = 'pika8';
  else if (p.lora === 'auto_pika' || p.knots === PIKA_6STEP_KNOTS) preset = 'pika6';
  else if (Number(p.steps) >= 20 && (!p.lora || p.lora === 'none')) preset = 'native25';
  return _pwMakeSlots({
    base: { target_task: t, submode: sub, prefer_role: p.prefer_role || (sub === 'multiref' ? 'ref2va' : 'fl2va'), checkpoint: p.checkpoint || 'auto', dit_quant: p.dit_quant || p.prefer_precision || 'auto', attn_quant: p.attn_quant || 'auto', vae_dec_quant: p.vae_dec_quant || 'int8', aspect: p.aspect || (t === 'image' ? '9:16' : '16:9'), mp: t === 'image' ? (p.megapixels || '4mp') : (p.mp || '0.98'), seconds: Number(p.seconds) || 5, pins: String(p.pins || ''), keyframe_until: Number(p.keyframe_until ?? 0.9), role_input_mode: p.role_input_mode || (sub === 'viggle_swap' && String(p.pins || '').trim() === '0' ? 'blended_frame' : 'character') },
    sampling: { preset, sampler: p.sampler || 'auto', steps: Number(p.steps ?? 0), cfg: Number(p.cfg ?? 1.0), shift: p.shift || '', knots: p.knots || '', dwd_adapter: p.dwd_adapter || '', spark_mode: p.spark_mode || 'on', spark_tau: p.spark_tau ?? null, spark_warmup: p.spark_warmup ?? null, spark_min_rows: p.spark_min_rows ?? null, spark_reblock_reuse: p.spark_reblock_reuse || 'on', ref_cache: p.ref_cache || 'off', step_cache: p.step_cache || 'off', spectral: p.spectral || 'off', window_mode: p.window_mode || 'auto', allow_variants: [] },
    loras: { primary: p.lora || 'none', primary_strength: Number(p.lora_strength ?? 1.0), secondary: p.lora2 || '', secondary_strength: Number(p.lora2_strength ?? 0.8), extra: Array.isArray(p.extra_loras) ? p.extra_loras.map(x => ({ ...x })) : [] },
    upscale: { latent: p.latent_upscaler || 'off', latent_enabled: (p.latent_upscaler || 'off') !== 'off', latent_mode: p.latent_upscaler_mode || 'split', latent_scale: Number(p.latent_upscaler_scale || 2.0), latent_denoise: Number(p.latent_upscaler_denoise ?? 0.45), pixel: p.upscaler || 'off', pixel_enabled: (p.upscaler || 'off') !== 'off', pixel_scale: Number(p.upscaler_scale || 2.0), pixel_detail: Number(p.upscaler_detail ?? 1.0), pixel_color_fix: p.upscaler_color_fix || 'lab', pixel_tile: Number(p.upscaler_tile || 0) },
    hardware: { vram_policy: p.vram_policy || _pwGetStatus()?.config?.vram_policy || 'auto', refiner_residency: p.refiner_residency || 'auto', video_codec: p.video_codec || _pwGetStatus()?.config?.video_codec || 'auto', audio_mode: p.audio_mode || 'generate', metadata_mode: p.metadata_mode || 'embed', preload_codecs: p.preload_codecs || 'auto' },
    bonus: { controlnet: p.controlnet || 'off', inpaint: sub === 'inpaint' },
  });
}

function _pwHydrateFromRecipe(recipe) {
  if (!recipe || typeof recipe !== 'object') return;
  _pwState.slots = _pwSlotsFromRecipe(recipe);
  _pwEnforceFoolproofing();
}

function _pwHydrateFromWorkspace(targetTask) {
  const t = ['video', 'image', 'swap'].includes(targetTask) ? targetTask : (['video', 'image', 'swap'].includes(store.task) ? store.task : 'video');
  const cfg = _pwGetStatus()?.config || {};
  const st = state[t] || state.video;
  if (store.mode === 'beginner' && st.activePreset) {
    _pwHydrateFromRecipe(st.activePreset);
    const apId = st.activePreset.id || '';
    _pwState.activeSceneId = _PW_SCENE_CARDS.some(c => c.id === apId) ? apId : '';
    _pwState.activeSavedId = _pwGetRecipes().some(r => r.id === apId) ? apId : '';
    _pwState.slots.base.aspect = ['custom', 'source', 'auto'].includes(st.aspect) ? _pwState.slots.base.aspect : (st.aspect || _pwState.slots.base.aspect);
    if (t === 'video') { _pwState.slots.base.seconds = Number(st.seconds) || _pwState.slots.base.seconds; _pwState.slots.hardware.audio_mode = st.audioMode || 'generate'; }
    return;
  }
  _pwState.activeSceneId = ''; _pwState.activeSavedId = '';
  const pfx = t === 'image' ? 'pi' : (t === 'swap' ? 'ps' : 'pv');
  const gVal = (id, fb) => document.getElementById(id)?.value ?? fb;
  const knots = String(gVal(pfx + 'Knots', '') || '').trim();
  const dwd = t === 'video' ? String(gVal('pvDwd', '') || '') : '';
  const lora = st.lora || (t === 'image' ? 'none' : 'auto');
  let preset = t === 'image' ? 'image_native' : 'pika6';
  if (dwd) preset = 'pih3_dwd';
  else if (knots === _PW_CZX15_KNOTS) preset = 'czx15';
  else if (String(lora).toLowerCase().includes('lightx2v') || String(lora).toLowerCase().includes('fl2v_turbo_8step')) preset = 'lightx2v8';
  else if (String(lora).toLowerCase().includes('anyflow')) preset = 'anyflow4';
  else if (Number(gVal(pfx + 'Steps', 0)) >= 20 && lora === 'none') preset = 'native25';

  _pwState.slots = _pwMakeSlots({
    base: {
      target_task: t, submode: t === 'swap' ? (st.engine || 'ref2va') : (st.submode || 'standard'),
      prefer_role: t === 'image' ? 'image' : (st.submode === 'multiref' ? 'ref2va' : 'fl2va'),
      checkpoint: gVal(pfx + 'Ckpt', 'auto'), dit_quant: gVal(pfx + 'DitQuant', 'auto'),
      attn_quant: gVal(pfx + 'AttnQuant', 'auto'), vae_dec_quant: gVal(pfx + 'VaeDec', 'int8'),
      aspect: ['custom', 'source', 'auto'].includes(st.aspect) ? (t === 'video' ? '16:9' : '9:16') : (st.aspect || '16:9'),
      mp: t === 'image' ? (st.mp === 'source' ? '4mp' : (st.mp || '4mp')) : (st.mp || '0.98'),
      seconds: t === 'video' ? (Number(st.seconds) || 5) : 5,
      pins: t === 'swap' ? String(st.pins || '') : '',
      keyframe_until: t === 'swap' ? Number(st.keyframeUntil ?? 0.9) : 0.9,
      role_input_mode: t === 'swap' ? (st.roleInputMode || 'character') : 'character',
    },
    sampling: {
      preset, sampler: gVal(pfx + 'Sampler', 'auto'), steps: Number(gVal(pfx + 'Steps', t === 'image' ? 6 : 0)) || (t === 'image' ? 6 : 0),
      cfg: Number(gVal(pfx + 'Cfg', 1.0)) || 1.0, shift: String(gVal(pfx + 'Shift', '') || ''), knots, dwd_adapter: dwd,
      spark_mode: t === 'image' ? 'off' : gVal(pfx + 'Spark', 'on'),
      spark_tau: gVal(pfx + 'Tau', '') ? Number(gVal(pfx + 'Tau', '')) : null,
      spark_warmup: gVal(pfx + 'Warm', '') ? Number(gVal(pfx + 'Warm', '')) : null,
      spark_min_rows: gVal(pfx + 'MinRows', '') ? Number(gVal(pfx + 'MinRows', '')) : null,
      spark_reblock_reuse: t === 'image' ? 'on' : (st.sparkReblockReuse || gVal(pfx + 'SparkReblockReuse', 'on')),
      ref_cache: t === 'image' ? 'off' : gVal(pfx + 'RefCache', 'off'),
      step_cache: t === 'image' ? 'off' : gVal(pfx + 'StepCache', 'off'),
      spectral: st.spectral || 'off', window_mode: t === 'image' ? 'off' : gVal(pfx + 'WinMode', 'auto'),
    },
    loras: {
      primary: lora === 'auto' ? 'auto_pika' : lora, primary_strength: Number(st.loraStr ?? (t === 'image' ? 0.8 : 1.0)),
      secondary: t === 'video' ? gVal('pvLora2', '') : '', secondary_strength: t === 'video' ? numOr(gVal('pvLora2Str', 0.8), 0.8) : 0.8,
      extra: Array.isArray(st.extraLoras) ? st.extraLoras.map(x => ({ ...x })) : [],
    },
    upscale: {
      latent: t === 'image' ? 'off' : (st.latentUpscaler || 'off'), latent_mode: st.latentUpscalerMode || 'split',
      latent_scale: Number(st.latentUpscalerScale || 2.0), latent_denoise: Number(st.latentUpscalerDenoise ?? 0.45),
      pixel: st.upscaler || 'off', pixel_scale: Number(st.upscalerScale || 2.0), pixel_detail: Number(st.upscalerDetail ?? 1.0),
      pixel_color_fix: st.upscalerColorFix || 'lab', pixel_tile: Number(st.upscalerTile || 0),
    },
    hardware: {
      vram_policy: cfg.vram_policy || 'auto', refiner_residency: gVal(pfx + 'RefinerRes', 'auto'),
      video_codec: cfg.video_codec || 'auto', audio_mode: t === 'video' ? (st.audioMode || 'generate') : (t === 'image' ? 'none' : 'generate'),
      metadata_mode: gVal(pfx + 'MetaMode', 'embed'),
    },
    bonus: { controlnet: t === 'image' ? 'off' : (st.controlnet || 'off'), refmod: (st.refmods || []).length > 0, inpaint: st.submode === 'inpaint', extend: st.submode === 'extend' },
  });
  _pwEnforceFoolproofing();
}

function _pwOriginMeta(rec) {
  const o = String(rec?.origin || rec?.source || 'builtin').toLowerCase();
  if (o === 'pro_capture') return { label: '专业模式打包', cls: 'origin-pro' };
  if (o === 'comfyui') return { label: 'ComfyUI 提取', cls: 'origin-comfy' };
  if (o === 'workshop' || o === 'workshop_v2') return { label: '工坊定制', cls: 'origin-pro' };
  if (o === 'tela_preset_v2' || o === 'imported') return { label: '分享导入', cls: 'origin-comfy' };
  return { label: '官方推荐', cls: '' };
}

/* ================= GLOBAL MODALS HOST (SAVE / UNIVERSAL IMPORT / EIGA) ================= */

function _pwEnsureGlobalModals() {
  const host = document.getElementById('pwGlobalModalsHost');
  if (!host || host.dataset?.mounted === '1') return;
  if (host.dataset) host.dataset.mounted = '1';
  host.innerHTML = `<div class="pw-modal-mask hidden" id="pwSaveModal" onclick="pwCloseSaveModal()"><div class="pw-modal-box" onclick="event.stopPropagation()">
    <div class="pw-sec-hd"><span class="pw-sec-title" id="pwSaveModalTitle" style="font-size:15px;">💾 保存到配置中心（通用协议 v2）</span><button type="button" class="btn btn-sm" onclick="pwCloseSaveModal()">关闭</button></div>
    ${_pwField('配置名称', '<input type="text" id="pwSaveName" placeholder="例如：我的 5090 电影 15步+超分" />')}
    ${_pwField('备注说明（方便以后回看或分享）', '<input type="text" id="pwSaveDesc" placeholder="例如：适合夜景人物特写，15步光影稳" />')}
    <div class="pw-knobs-grid">${_pwField('分类归属', '<select id="pwSaveCat"><option value="original">🎯 原版配置</option><option value="cinema">🎬 高清电影模式</option><option value="mainstream">★ 常用主力</option><option value="fast">⚡ 快速抽卡验证</option><option value="modes">🎞️ 专场模式</option></select>')}${_pwField('创作者署名（可选）', '<input type="text" id="pwSaveAuthor" placeholder="例如：你的昵称 / UP主名" />')}</div>
    ${_pwField('场景标签（可选，逗号分隔）', '<input type="text" id="pwSaveTags" placeholder="电影感, 15步渐进" />')}
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-top:4px;"><button type="button" class="btn" onclick="pwExportCurrentJson()">📤 顺手导出 .tela-preset.json</button><div style="display:flex;gap:8px;"><button type="button" class="btn" onclick="pwCloseSaveModal()">取消</button><button type="button" class="btn btn-blue" onclick="pwConfirmSavePreset()">确认保存</button></div></div>
  </div></div>
  <div class="pw-modal-mask hidden" id="pwImportModal" onclick="pwCloseImportModal()"><div class="pw-modal-box" style="width:min(640px,95vw);" onclick="event.stopPropagation()">
    <div class="pw-sec-hd"><span class="pw-sec-title" style="font-size:15.5px;">📥 万能配置导入（Tela 分享卡 + ComfyUI 工作流）</span><button type="button" class="btn btn-sm" onclick="pwCloseImportModal()">关闭</button></div>
    <div class="pw-sec-hint" style="font-size:12px;color:var(--ink-2);line-height:1.5;">不用区分格式：拖入或粘贴别人的 <b>.tela-preset.json</b> 配置卡，或者 <b>ComfyUI 工作流 JSON</b>，系统自动提取 Sigmas 曲线、Spark、叠挂 LoRA 与超分，直接变成新手可用配置卡！</div>
    <div class="pw-import-drop" id="pwModalImportDrop" ondragover="pwOnModalImportDragOver(event)" ondragleave="pwOnModalImportDragLeave()" ondrop="pwOnModalImportDrop(event)" onclick="pwTriggerImportPick()"><span>📂 拖入 <b>.tela-preset.json</b> 或 <b>ComfyUI .json</b> 文件，或点此选择文件</span><span class="btn btn-sm btn-blue">选择文件</span></div>
    <input type="file" id="pwImportFileInput" accept=".json,.tela-preset.json" class="hidden" onchange="pwHandleImportFile(event)" />
    ${_pwField('或直接粘贴 JSON 文本（支持 ComfyUI API / 工作流 JSON）', '<textarea id="pwImportJsonText" class="mono" rows="5" style="width:100%;padding:8px;border-radius:9px;border:1px solid var(--line);background:var(--soft);font-size:11.5px;" placeholder="把 .tela-preset.json 或 ComfyUI JSON 粘贴在这里，再点「解析识别」..."></textarea>')}
    <div id="pwImportPreviewBox"></div>
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;"><button type="button" class="btn" onclick="pwParseImportTextarea()">🔍 解析识别 JSON</button><div style="display:flex;gap:8px;"><button type="button" class="btn" onclick="pwCloseImportModal()">取消</button><button type="button" class="btn btn-blue" id="pwBtnCommitImport" disabled onclick="pwCommitUniversalImport()">保存并立即套用</button></div></div>
  </div></div>`;
}

/* ================= SHARED EXPORTS FOR BEGINNER WIZARD ================= */

export function pwGetGpuTier() { return _pwDetectGpuTier(); }
export function pwGetSceneCards(t) {
  const list = t === 'video' ? _PW_SCENE_CARDS : (_PW_EXTRA_TASK_CARDS[t] || []);
  return list.map(c => ({ ...c, slots: _pwResolveCardSlots(c) }));
}
export function pwGetCategoryGroups(t) { return _PW_CAT_GROUPS[t] || _PW_CAT_GROUPS.video; }
export function pwInferCategory(item) { return _pwInferCategory(item); }
export function pwCheckPresetMissing(presetObj) { return _pwCheckPresetMissing(presetObj); }
export function pwOriginMeta(rec) { return _pwOriginMeta(rec); }
export function pwCompileSlotsToV2(customSlots = null) { return _pwCompileToV2Payload(customSlots); }
export function pwHydrateRecipeToWorkshop(recipe) { _pwHydrateFromRecipe(recipe); }
export function pwSyncHardwareSettings(slotsObj) { return _pwSyncSettingsIfChanged(slotsObj); }
export function pwReadAndImportFile(file, opts = {}) { return _pwReadAndImportFile(file, opts); }
export function pwSetImportTargetTask(t) { _pwState.importTargetTask = t || 'video'; }
export function pwGetDefaultRecipeId() { return _pwGetStorage(_PW_DEFAULT_RECIPE_KEY) || ''; }

/* ================= LIVE HUD & WORKSHOP BOARD RENDERING ================= */

function _pwComputeResolutionChain(customSlots = null) {
  const s = customSlots || _pwState.slots;
  const pi = pwPluginInfo(s);
  const t = s.base.target_task || 'video';
  const baseSz = t === 'image'
    ? (IMAGE_SIZES[`${s.base.aspect || '9:16'}|${String(s.base.mp || '4mp').toLowerCase()}`] || '1536x2720')
    : ((VIDEO_SIZES[String(s.base.mp || '0.98')] || VIDEO_SIZES['0.98'])[s.base.aspect === 'auto' ? '16:9' : (s.base.aspect || '16:9')] || '1312x736');
  const m = baseSz.match(/^(\d+)x(\d+)$/i);
  let w = m ? Number(m[1]) : 1312;
  let h = m ? Number(m[2]) : 736;
  const stages = [{ label: t === 'image' ? '基础生图' : '基础生成', size: s.base.aspect === 'auto' ? '随原视频' : `${w}×${h}`, isUp: false }];
  if (pi.latentActive) {
    const sc = Number(s.upscale.latent_scale) || 2.0;
    w = Math.round((w * sc) / 16) * 16; h = Math.round((h * sc) / 16) * 16;
    stages.push({ label: `潜空间二采 ${sc}×`, size: s.base.aspect === 'auto' ? `原片×${sc}` : `${w}×${h}`, isUp: true });
  }
  if (pi.pixelActive) {
    const psc = pi.pixelModel === 'relayvsr-x4' ? 4 : (Number(s.upscale.pixel_scale) || 2);
    w = Math.round(w * psc); h = Math.round(h * psc);
    stages.push({ label: `${pi.pixelModel.startsWith('seedvr2') ? 'SeedVR2' : 'RelayVSR'} ${psc}×`, size: s.base.aspect === 'auto' ? `原片×${psc}` : `${w}×${h}`, isUp: true });
  }
  return stages;
}

function _pwEstimateTimeText(customSlots = null) {
  const s = customSlots || _pwState.slots;
  const pi = pwPluginInfo(s);
  const gpu = _pwDetectGpuTier();
  const mul = gpu.tier === 'blackwell_32g' ? 0.65 : (gpu.tier === 'high_24g' ? 0.9 : (gpu.tier === 'mid_16g' ? 1.35 : 2.1));
  if (s.base.target_task === 'image') {
    const base = Math.max(4, Math.round((Number(s.sampling.steps) || 6) * 1.4 * mul)) + (pi.pixelActive ? (pi.pixelModel.startsWith('seedvr2') ? 10 : 3) : 0);
    return `约 ${base}s – ${Math.round(base * 1.4)}s`;
  }
  const steps = s.sampling.knots ? Math.max(4, s.sampling.knots.split(',').length - 1) : (Number(s.sampling.steps) || 6);
  const secF = Math.max(0.6, (Number(s.base.seconds) || 5) / 5);
  const mpF = Number(s.base.mp || 0.98) <= 0.55 ? 0.62 : (Number(s.base.mp || 0.98) >= 1.4 ? 1.55 : 1.0);
  let est = steps * 2.6 * secF * mpF * mul * (s.sampling.dwd_adapter === 'auto_pih3' ? 0.6 : 1.0);
  if (pi.latentActive) est += 14 * secF * mul;
  if (pi.pixelActive) est += (pi.pixelModel.startsWith('seedvr2') ? 22 : 5) * secF;
  const lo = Math.max(6, Math.round(est * 0.85));
  const hi = Math.max(lo + 4, Math.round(est * 1.25));
  return hi >= 120 ? `约 ${(lo / 60).toFixed(1)} – ${(hi / 60).toFixed(1)} 分钟` : `约 ${lo}s – ${hi}s`;
}

function _pwShortMissLabel(miss) {
  return String(miss?.label || '').replace(/\s*·\s*(点此)?(去模型管家补齐|去补齐|打开模型管家查看).*$/, '').trim();
}

function _pwCountMissingModels(slotsObj, presetObj = null) {
  const st = _pwGetStatus();
  if (!st?.models) return { count: 0, items: [], first: null };
  const s = slotsObj || _pwState.slots;
  const seen = new Set();
  const items = [];
  const add = m => {
    if (!m) return;
    const key = m.pkgId || m.label;
    if (seen.has(key)) return;
    seen.add(key);
    items.push(m);
  };
  ['base', 'sampling', 'loras', 'upscale'].forEach(k => add(_pwCheckSlotMissing(k, s)));
  const cat = st.models.catalog || [];
  const loras = (st.models.available_loras || []).map(l => String(l.filename || '').toLowerCase());
  const reqs = Array.isArray(presetObj?.required_models) ? presetObj.required_models : (presetObj?.params?.referenced_models || []);
  for (const r of reqs) {
    const cItem = cat.find(x => x.id === r);
    if (cItem && !cItem.installed) add({ pkgId: cItem.id, label: `缺少 ${cItem.name || cItem.id}` });
    else if (!cItem && String(r).toLowerCase().endsWith('.safetensors') && !loras.some(fn => fn.includes(String(r).toLowerCase()))) {
      add({ pkgId: '', label: `缺少 ${r}` });
    }
  }
  return { count: items.length, items, first: items[0] || null };
}

function _pwEstimatePeakVramGb(slotsObj) {
  const s = slotsObj || _pwState.slots;
  const t = s.base.target_task || 'video';
  let gb = 9;
  if (t === 'image') {
    const mp = parseFloat(String(s.base.mp || '4mp')) || 4;
    gb = mp >= 12 ? 16 : (mp >= 8 ? 13 : (mp >= 4 ? 10 : 8));
  } else {
    const mp = Number(s.base.mp || 0.98);
    gb = mp >= 1.9 ? 22 : (mp >= 1.4 ? 18 : (mp >= 0.9 ? 14 : (mp >= 0.65 ? 11 : 9)));
    const sec = Number(s.base.seconds) || 5;
    if (sec > 20) gb += 4;
    else if (sec > 10) gb += 2;
    if (s.sampling.preset === 'czx15' || s.sampling.preset === 'native25') gb += 1.5;
    if (s.sampling.dwd_adapter === 'auto_pih3') gb -= 1.5;
  }
  if (s.base.dit_quant === 'bf16') gb += 10;
  else if (s.base.dit_quant === 'int8') gb += 2;
  const pi = pwPluginInfo(s);
  if (pi.latentActive) gb += s.hardware.refiner_residency === 'host' ? 2 : 5;
  if (pi.pixelActive) {
    if (pi.pixelModel === 'seedvr2-7b') gb += s.upscale.pixel_tile > 0 ? 4 : 11;
    else if (pi.pixelModel === 'seedvr2-3b') gb += s.upscale.pixel_tile > 0 ? 2 : 5;
    else gb += 1.5;
  }
  if (t !== 'image' && s.hardware.audio_mode === 'none') gb -= 1;
  if (s.hardware.vram_policy === 'low_vram') gb *= 0.68;
  return Math.max(6, Math.round(gb));
}

function _pwEvaluateConfigHealth(slotsObj, presetObj = null) {
  const s = slotsObj || _pwState.slots;
  const gpu = _pwDetectGpuTier();
  const miss = _pwCountMissingModels(s, presetObj);
  const estVram = _pwEstimatePeakVramGb(s);
  const gpuVram = Math.max(4, Math.round(Number(gpu.vram) || 12));
  const ratio = estVram / gpuVram;
  const stages = _pwComputeResolutionChain(s);
  const finalSize = stages[stages.length - 1]?.size || '';
  const eta = _pwEstimateTimeText(s);
  const baseSum = _pwSlotSummary('base', s).main;
  const smpSum = _pwSlotSummary('sampling', s).main;
  const pi = pwPluginInfo(s);
  const upSum = (pi.latentActive || pi.pixelActive) ? _pwSlotSummary('upscale', s).main : '';
  const flowText = [baseSum, smpSum, upSum].filter(Boolean).join(' · ');
  let status = 'ok'; let pill = '🟢 本机稳跑'; let cls = 'is-ok'; let level = 'ok';
  if (miss.count > 0) { status = 'missing'; pill = `🟠 缺 ${miss.count} 个模型`; cls = 'is-missing'; level = 'warn'; }
  else if (ratio > 0.96) { status = 'over'; pill = '🔴 显存可能爆掉'; cls = 'is-over'; level = 'err'; }
  else if (ratio > 0.78) { status = 'tight'; pill = '🟡 显存吃紧'; cls = 'is-tight'; level = 'warn'; }
  return { status, pill, cls, level, estVram, gpuVram, ratio, vramNote: `显存约 ${estVram}G/${gpuVram}G`, stages, finalSize, eta, flowText, missing: miss.first, missingCount: miss.count };
}

function _pwInstalledModelSummary() {
  const m = _pwGetStatus()?.models;
  if (!m) return '模型状态检测中...';
  const cat = Array.isArray(m.catalog) ? m.catalog : [];
  if (cat.length) {
    const inst = cat.filter(x => x.installed).length;
    return `本地模型 ${inst} / ${cat.length} 项已装`;
  }
  const dits = (m.available_dit || []).length;
  const loras = (m.available_loras || []).length;
  return `已检测到 ${dits} 个底模 · ${loras} 个 LoRA`;
}

function _pwScheduleLiveHudPreview(immediate = false) {
  if (!_pwState.open) return;
  clearTimeout(_pwState.previewTimer);
  _pwState.previewTimer = setTimeout(() => { _pwRunLiveHudPreview(); }, immediate ? 10 : 180);
}

async function _pwRunLiveHudPreview() {
  if (!_pwState.open || !_pwGetStatus()) return;
  const seq = ++_pwState.previewSeq;
  const compiled = _pwCompileToV2Payload();
  const t = compiled.target_task;
  const p = { ...compiled.params };
  if (t === 'video') {
    p.prompt = p.prompt || 'Cinematic scene preview';
    if (p.video_submode === 'fl2va') p.first_frame = '<first_frame>';
    if (p.video_submode === 'inpaint') { p.canvas_path = '<canvas>'; p.mask_path = '<mask>'; }
    if (p.video_submode === 'extend') p.extend_clip = '<extend_clip>';
  } else if (t === 'swap') { p.guide_video = '<guide_video>'; p.role_image = '<role_image>'; }
  else { p.prompt = p.prompt || 'Editorial portrait preview'; }
  _pwState.previewLoading = true;
  _pwUpdateHudDom();
  try {
    _pwState.previewAbort?.abort?.();
    const ctrl = typeof AbortController === 'function' ? new AbortController() : null;
    _pwState.previewAbort = ctrl;
    const resp = await fetch('/api/preview-cmd', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ task: t, mode: 'pro', params: p }), ...(ctrl ? { signal: ctrl.signal } : {}) });
    const plan = await resp.json();
    if (seq !== _pwState.previewSeq) return;
    _pwState.previewPlan = plan;
  } catch (err) {
    if (err && err.name === 'AbortError') return;
  } finally {
    if (seq === _pwState.previewSeq) { _pwState.previewLoading = false; _pwUpdateHudDom(); }
  }
}

function _pwRenderEnergyConduits() {
  const mounted = _PW_SLOTS_META.map(m => _pwIsSlotMounted(m.key));
  const xs = [10, 30, 50, 70, 90];
  let lines = '';
  for (let i = 0; i < xs.length - 1; i++) {
    lines += `<line x1="${xs[i]}%" y1="18" x2="${xs[i + 1]}%" y2="18" class="pw-conduit-base" />`;
    if (mounted[i] && mounted[i + 1]) lines += `<line x1="${xs[i]}%" y1="18" x2="${xs[i + 1]}%" y2="18" class="pw-conduit-pulse" stroke="url(#pwGrad${i})" />`;
    else if (mounted[i]) {
      let nxt = i + 2;
      while (nxt < xs.length && !mounted[nxt]) nxt++;
      if (nxt < xs.length) lines += `<line x1="${xs[i]}%" y1="18" x2="${xs[nxt]}%" y2="18" class="pw-conduit-pulse" stroke="url(#pwGrad${i})" opacity="0.72" />`;
    }
  }
  return `<svg class="pw-conduit-svg" viewBox="0 0 1000 36" preserveAspectRatio="none" aria-hidden="true"><defs><linearGradient id="pwGrad0" x1="0%" y1="0%" x2="100%" y2="0%"><stop offset="0%" stop-color="#3B82F6"/><stop offset="100%" stop-color="#06B6D4"/></linearGradient><linearGradient id="pwGrad1" x1="0%" y1="0%" x2="100%" y2="0%"><stop offset="0%" stop-color="#06B6D4"/><stop offset="100%" stop-color="#8B5CF6"/></linearGradient><linearGradient id="pwGrad2" x1="0%" y1="0%" x2="100%" y2="0%"><stop offset="0%" stop-color="#8B5CF6"/><stop offset="100%" stop-color="#10B981"/></linearGradient><linearGradient id="pwGrad3" x1="0%" y1="0%" x2="100%" y2="0%"><stop offset="0%" stop-color="#10B981"/><stop offset="100%" stop-color="#F59E0B"/></linearGradient></defs>${lines}</svg>`;
}

function _pwAdvWrap(slotKey, inner) {
  return `<details class="pw-adv-fold"${_pwState.advOpen[slotKey] ? ' open' : ''} ontoggle="pwToggleAdvFold('${slotKey}',this.open)"><summary><span>▸ 展开专业参数（高级玩家可微调）</span><span class="pw-adv-hint">小白可直接跳过</span></summary><div class="pw-knobs-box">${inner}</div></details>`;
}

function _pwRenderPartsBin() {
  const sel = _pwState.selectedSlot;
  const s = _pwState.slots;
  const t = s.base.target_task || 'video';
  const m = _pwGetStatus()?.models || {};
  const dits = m.available_dit || [];
  const loras = (m.available_loras || []).filter(l => l.role !== 'codecopsd' && l.role !== 'dwd_adapter');

  if (sel === 'base') {
    const pi = pwPluginInfo(s);
    const modeCards = t === 'video'
      ? [['standard', '文生 / 单图生视频', '输入描述或单张图片快速出片，省心通用。', '通用'], ['fl2va', '首尾帧控制', '传首尾帧控制起止画面，动作与运镜过渡更稳。', '首尾帧'], ['multiref', '多图参考 / 锁脸', '必须上传人物/角色参考图，底座自动锁定 Ref2VA 模型。', '锁 Ref2VA'], ['extend', '视频无缝续拍', '上传前续视频无缝接续动作与声音，画幅自动跟随原视频。', '续拍']]
      : (t === 'image'
        ? [['standard', '原生超清生图', '6 步原生出 2K–5K 大图，细节与中文排版俱佳。', '推荐'], ['inpaint', '局部重绘修图', '涂抹遮罩定点替换物体、服装或修脸修手。', '修图']]
        : [['viggle_blend', 'Viggle 首帧融图换人（推荐）', '上传融进原视频首帧的融图，自动锁第 0 帧，换脸光影最稳。', '推荐'], ['viggle_swap', 'Viggle 自由换人', '直接传角色照片即可，大幅度舞蹈跑跳动作贴合极稳。', '6步'], ['ref2va', 'Ref2VA 高清直换', '直接传角色照，五官还原度高，适合高清特写。', '高清'], ['viggle_edit', 'Viggle 视频编辑', '用文字 + 参考图直接改服装、场景与元素。', '编辑']]);
    const filteredDits = t === 'image' ? dits.filter(d => d.role !== 'remake_swap' && d.role !== 'remake_edit') : (t === 'swap' ? dits.filter(d => d.role !== 'image') : (pi.isRefLocked ? dits.filter(d => d.role === 'ref2va' || d.role === 'general') : dits.filter(d => d.role !== 'image' && d.role !== 'remake_swap' && d.role !== 'remake_edit')));
    const mpPairs = t === 'image' ? ['1mp', '2mp', '4mp', '6mp', '8mp', '12mp', '16mp'].map(v => [v, v.toUpperCase()]) : [['0.4', '0.4MP 极速'], ['0.5', '0.5MP 省显存'], ['0.7', '0.7MP 均衡'], ['0.98', '0.98MP 高清'], ['1.5', '1.5MP 超清'], ['2.0', '2.0MP 旗舰']];
    const isCurMode = val => val === 'viggle_blend' ? (s.base.submode === 'viggle_swap' && s.base.role_input_mode === 'blended_frame') : (val === 'viggle_swap' ? (s.base.submode === 'viggle_swap' && s.base.role_input_mode !== 'blended_frame') : s.base.submode === val);
    const lockNote = pi.isRefLocked ? '<div class="pw-ref-lock-badge">🔒 多图参考 / 锁脸模式：底座已锁定为支持 Ref2VA 的模型</div>' : '';
    const advInner = `${lockNote}<div class="pw-knobs-grid">
      ${_pwField('DiT 主模型权重', `<select onchange="pwUpdateField('base','checkpoint',this.value)"><option value="auto"${s.base.checkpoint === 'auto' ? ' selected' : ''}>${pi.isRefLocked ? '自动选择支持 Ref2VA 的底座' : '自动选择最佳已装底座'}</option>${filteredDits.map(d => `<option value="${esc(d.filename)}"${s.base.checkpoint === d.filename ? ' selected' : ''} data-i18n-skip>${esc(d.filename)} (${esc(String(d.precision || '').toUpperCase())})</option>`).join('')}</select>`)}
      ${_pwField('DiT 量化精度', `<select onchange="pwUpdateField('base','dit_quant',this.value)">${_pwOpts([['auto', '自动'], ['nvfp4', 'NVFP4 (50系满血)'], ['nvfp4a8', 'NVFP4A8'], ['w4a8', 'W4A8 / INT4 (省显存)'], ['int8', 'INT8 (高兼容)'], ['bf16', 'BF16 原精度']], s.base.dit_quant)}</select>`)}
      ${_pwField('注意力精度 (Attn)', `<select onchange="pwUpdateField('base','attn_quant',this.value)">${_pwOpts([['auto', '自动 (默认)'], ['fp8', 'FP8 · 干净抗油腻 (40/50系)'], ['int8', 'INT8 · 通用抗油腻'], ['fp4', 'FP4 · 50系极速']], s.base.attn_quant || 'auto')}</select>`)}
      ${t !== 'image' ? _pwField('VAE 解码精度', `<select onchange="pwUpdateField('base','vae_dec_quant',this.value)">${_pwOpts([['int8', 'int8 (默认)'], ['int8:bf16', 'int8:bf16 (BF16 更细腻)'], ['fp16', 'fp16 (无损 · 需FP16 VAE)'], ['int4', 'int4 (仅30系省显存)']], s.base.vae_dec_quant || 'int8')}</select>`) : ''}
      ${_pwField('画幅比例', `<select onchange="pwUpdateField('base','aspect',this.value)">${_pwOpts(['auto', '16:9', '9:16', '21:9', '4:3', '3:4', '1:1'].map(a => [a, a === 'auto' ? '自动匹配原视频' : a]), s.base.aspect)}</select>`)}
      ${_pwField('基础清晰度', `<select onchange="pwUpdateField('base','mp',this.value)">${_pwOpts(mpPairs, String(s.base.mp).toLowerCase())}</select>`)}
      ${t !== 'image' ? _pwField(`<span>视频时长</span><span class="mono">${esc(s.base.seconds)} 秒</span>`, `<select onchange="pwUpdateField('base','seconds',Number(this.value))">${_pwOpts([3, 5, 10, 15, 20, 30].map(v => [v, v + ' 秒']), s.base.seconds)}</select>`) : ''}
      ${t === 'swap' && s.base.submode === 'viggle_swap' ? _pwField('关键帧锚定 (--pins)', `<input type="text" class="mono" value="${esc(s.base.pins || '')}" placeholder="0=锁定首帧融图，留空=不锁" onchange="pwUpdateField('base','pins',this.value)" />`) : ''}
    </div>`;
    return `<div class="pw-parts-grid">${modeCards.map(([val, name, desc, tag]) => {
      const on = isCurMode(val);
      return `<div class="pw-part-card ${on ? 'is-mounted' : ''}" draggable="true" ondragstart="pwOnPartDragStart(event,'base','${esc(val)}')" onclick="pwMountPart('base','${esc(val)}')"><div class="pw-part-hd"><span class="pw-part-name">${esc(name)}</span><span class="pw-part-pill">${on ? '✓ 已选中' : esc(tag)}</span></div><div class="pw-part-desc">${esc(desc)}</div></div>`;
    }).join('')}</div>${_pwAdvWrap('base', advInner)}`;
  }

  if (sel === 'sampling') {
    if (t === 'image') {
      const adv = `<div class="pw-knobs-grid">${_pwField(`<span>采样步数</span><span class="mono">${esc(s.sampling.steps || 6)}</span>`, `<input type="range" min="4" max="28" step="1" value="${esc(s.sampling.steps || 6)}" oninput="pwUpdateField('sampling','steps',Number(this.value))" />`)}${_pwField(`<span>CFG 引导强度</span><span class="mono">${esc(s.sampling.cfg ?? 1.0)}</span>`, `<input type="range" min="1" max="5" step="0.5" value="${esc(s.sampling.cfg ?? 1.0)}" oninput="pwUpdateField('sampling','cfg',Number(this.value))" />`)}${_pwField('注意力精度 (Attn)', `<select onchange="pwUpdateField('base','attn_quant',this.value)">${_pwOpts([['auto', '自动'], ['fp8', 'FP8 (干净)'], ['int8', 'INT8'], ['fp4', 'FP4 (50系极速)']], s.base.attn_quant || 'auto')}</select>`)}</div>`;
      return `<div class="pw-parts-grid"><div class="pw-part-card ${Number(s.sampling.steps) <= 8 ? 'is-mounted' : ''}" onclick="pwUpdateField('sampling','steps',6)"><div class="pw-part-hd"><span class="pw-part-name">6 步标准精图</span><span class="pw-part-pill">✓ 推荐</span></div><div class="pw-part-desc">兼顾锐度、皮肤纹理与中文文字排版，日常首选。</div></div><div class="pw-part-card ${Number(s.sampling.steps) >= 12 ? 'is-mounted' : ''}" onclick="pwUpdateField('sampling','steps',15)"><div class="pw-part-hd"><span class="pw-part-name">15 步细绘模式</span><span class="pw-part-pill">细节加强</span></div><div class="pw-part-desc">适合复杂构图与局部重绘精修。</div></div></div>${_pwAdvWrap('sampling', adv)}`;
    }
    const accelBar = `<div class="pw-accel-bar"><div class="pw-accel-hd"><span>⚡ 底层注意力与稀疏加速</span><span class="pw-accel-tip">画面发油腻/塑料感时，建议关闭 Spark 切 Dense 全量注意力，或将 Attn 设为 FP8 / VAE 设为 BF16</span></div><div class="pw-accel-grid">
      ${_pwField('Spark 稀疏注意力', `<select onchange="pwUpdateField('sampling','spark_mode',this.value)">${_pwOpts([['off', '关闭 · Dense 全量（最抗油腻）'], ['auto', '自动（画质优先时自动关）'], ['on', '开启 · Spark 稀疏加速']], s.sampling.spark_mode || 'on')}</select>`)}
      ${_pwField('注意力精度 (Attn)', `<select onchange="pwUpdateField('base','attn_quant',this.value)">${_pwOpts([['auto', '自动 (默认)'], ['fp8', 'FP8 · 干净抗油腻'], ['int8', 'INT8 · 通用'], ['fp4', 'FP4 · 50系极速']], s.base.attn_quant || 'auto')}</select>`)}
      ${_pwField('Spark 块序复用', `<select onchange="pwUpdateField('sampling','spark_reblock_reuse',this.value)">${_pwOpts([['on', '复用上步 (默认快)'], ['off', '每步重算 (少步更细)']], s.sampling.spark_reblock_reuse || 'on')}</select>`)}
      ${_pwField('VAE 解码精度', `<select onchange="pwUpdateField('base','vae_dec_quant',this.value)">${_pwOpts([['int8', 'int8 (默认)'], ['int8:bf16', 'int8:bf16 (BF16 细腻)'], ['fp16', 'fp16 (无损)'], ['int4', 'int4 (30系省显存)']], s.base.vae_dec_quant || 'int8')}</select>`)}
    </div></div>`;
    const adv = `<div class="pw-knobs-grid">
      ${_pwField('采样器', `<select onchange="pwUpdateField('sampling','sampler',this.value)">${_pwOpts(['auto', 'euler', 'lcm', 'res_2s', 'piflow'].map(v => [v, v]), s.sampling.sampler)}</select>`)}
      ${_pwField(`<span>步数 (0=跟曲线)</span><span class="mono">${esc(s.sampling.steps)}</span>`, `<input type="number" class="mono" min="0" max="50" value="${esc(s.sampling.steps)}" onchange="pwUpdateField('sampling','steps',Number(this.value))" />`)}
      ${_pwField(`<span>CFG</span><span class="mono">${esc(s.sampling.cfg)}</span>`, `<input type="number" class="mono" min="1" max="8" step="0.5" value="${esc(s.sampling.cfg)}" onchange="pwUpdateField('sampling','cfg',Number(this.value))" />`)}
      ${_pwField('Shift (视/音)', `<input type="text" class="mono" value="${esc(s.sampling.shift || '')}" placeholder="如 6/3 或留空" onchange="pwUpdateField('sampling','shift',this.value)" />`)}
      ${_pwField('Spark 阈值 Tau', `<input type="number" class="mono" step="0.1" min="0.1" max="5" value="${esc(s.sampling.spark_tau ?? '')}" placeholder="默认 1.3（越大越细）" onchange="pwUpdateField('sampling','spark_tau',this.value===''?null:Number(this.value))" />`)}
      ${_pwField('Spark 预热 Warmup', `<input type="number" class="mono" step="0.05" min="0" max="1" value="${esc(s.sampling.spark_warmup ?? '')}" placeholder="如 0.2（留空默认）" onchange="pwUpdateField('sampling','spark_warmup',this.value===''?null:Number(this.value))" />`)}
      ${_pwField('Spark Min Rows', `<input type="number" class="mono" step="1024" min="0" value="${esc(s.sampling.spark_min_rows ?? '')}" placeholder="如 12288" onchange="pwUpdateField('sampling','spark_min_rows',this.value===''?null:Number(this.value))" />`)}
      ${_pwField('步间缓存加速', `<select onchange="pwUpdateField('sampling','step_cache',this.value)">${_pwOpts([['off', '关闭 (推荐)'], ['tea', 'TeaCache'], ['taylor', 'TaylorCache'], ['reuse', 'Reuse'], ['liteca', 'LiteCa (≥10步)']], s.sampling.step_cache)}</select>`)}
      ${_pwField('频谱加速 Spectral', `<select onchange="pwUpdateField('sampling','spectral',this.value)">${_pwOpts([['off', '关闭 (默认)'], ['on', '开启'], ['speed', '极速模式']], s.sampling.spectral)}</select>`)}
      ${_pwField('DnA 参考缓存', `<select onchange="pwUpdateField('sampling','ref_cache',this.value)">${_pwOpts([['off', '关闭 (默认)'], ['auto', 'auto (自动)'], ['dna', 'dna (强制开启)']], s.sampling.ref_cache || 'off')}</select>`)}
      ${_pwField('自定义 Sigma 曲线', `<input type="text" class="mono" value="${esc(s.sampling.knots || '')}" placeholder="留空自动，或粘贴逗号曲线" onchange="pwUpdateField('sampling','knots',this.value)" />`)}
    </div>`;
    const fam = _pwVariantFamilyFor(s.sampling.preset);
    const avOn = (s.sampling.allow_variants || []).length > 1;
    const varOptRow = (fam.length > 1 || avOn) ? `<div class="pw-up-opt-row"><label class="pw-plug-chk${avOn ? ' is-on' : ''}"><input type="checkbox"${avOn ? ' checked' : ''} onchange="pwToggleAllowVariants(this.checked)" /><span>允许小白在新手模式切换步数档位（取消勾选则完全定死当前步数）</span></label></div>` : '';
    return `${varOptRow}<div class="pw-parts-grid">${_PW_SAMPLING_PRESETS.map(pr => {
      const on = s.sampling.preset === pr.id;
      return `<div class="pw-part-card ${on ? 'is-mounted' : ''}" draggable="true" ondragstart="pwOnPartDragStart(event,'sampling','${esc(pr.id)}')" onclick="pwMountPart('sampling','${esc(pr.id)}')"><div class="pw-part-hd"><span class="pw-part-name">${esc(pr.name)}</span><span class="pw-part-pill">${on ? '✓ 已选中' : esc(pr.badge)}</span></div><div class="pw-part-desc">${esc(pr.sub)}</div></div>`;
    }).join('')}</div>${accelBar}${_pwAdvWrap('sampling', adv)}`;
  }

  if (sel === 'loras') {
    const locked = (t === 'swap' && (s.base.submode === 'viggle_swap' || s.base.submode === 'viggle_edit')) || s.sampling.dwd_adapter === 'auto_pih3';
    const quickLoras = [['none', '不叠加（原生直出）', '电影 15 步或 Viggle 推荐不挂加速滤镜。', '默认'], ['auto_pika', 'Pika 6步 Flex', '日常出片最常用的均衡加速。', '6步'], ['auto_pika_8step', 'Pika 8步 HD', '细节与动态更强的 Pika 8步档。', '8步HD'], ['auto_lightx2v', 'LightX2V 8步加速', '官方主力加速，大动态镜头最稳。', '8步'], ['auto_lightx2v_4step', 'LightX2V 4步极速', 'Turbo 4步兼容加速档。', '4步'], ['auto_anyflow2', 'AnyFlow 连续轨加速', '4/6/8 步自由切换抽卡验证。', '抽卡']];
    const adv = `<div class="pw-knobs-grid">
      ${_pwField('指定主 LoRA 文件', `<select ${locked ? 'disabled' : ''} onchange="pwUpdateField('loras','primary',this.value)">${_pwOpts([['none', '不使用'], ['auto_lightx2v', '自动：LightX2V 8步'], ['auto_lightx2v_4step', '自动：LightX2V 4步'], ['auto_anyflow2', '自动：AnyFlow2 连续轨'], ['auto_pika', '自动：Pika 6步 Flex'], ['auto_pika_8step', '自动：Pika 8步 HD']], s.loras.primary)}${loras.map(l => `<option value="${esc(l.filename)}"${s.loras.primary === l.filename ? ' selected' : ''} data-i18n-skip>${esc(l.filename)} (${l.size_gb}G)</option>`).join('')}</select>`)}
      ${_pwField(`<span>主强度</span><span class="mono">${esc(Number(s.loras.primary_strength ?? 1.0).toFixed(2))}</span>`, `<input type="range" min="0" max="2" step="0.05" value="${esc(s.loras.primary_strength ?? 1.0)}" ${locked ? 'disabled' : ''} oninput="pwUpdateField('loras','primary_strength',Number(this.value))" />`)}
      ${_pwField('副 LoRA（风格叠挂）', `<select ${locked ? 'disabled' : ''} onchange="pwUpdateField('loras','secondary',this.value)"><option value=""${!s.loras.secondary ? ' selected' : ''}>不挂载</option>${loras.map(l => `<option value="${esc(l.filename)}"${s.loras.secondary === l.filename ? ' selected' : ''} data-i18n-skip>${esc(l.filename)} (${l.size_gb}G)</option>`).join('')}</select>`)}
      ${_pwField(`<span>副强度</span><span class="mono">${esc(Number(s.loras.secondary_strength ?? 0.8).toFixed(2))}</span>`, `<input type="range" min="0" max="2" step="0.05" value="${esc(s.loras.secondary_strength ?? 0.8)}" ${locked ? 'disabled' : ''} oninput="pwUpdateField('loras','secondary_strength',Number(this.value))" />`)}
    </div><div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;"><span class="pw-sec-hint">额外叠挂：${(s.loras.extra || []).length} 个</span><button type="button" class="btn btn-sm" ${locked ? 'disabled' : ''} onclick="pwAddExtraLora()">+ 叠挂一个额外 LoRA</button></div>${(s.loras.extra || []).map((ex, idx) => `<div style="display:flex;gap:8px;align-items:center;"><select style="flex:1;min-width:0;padding:5px 8px;border-radius:8px;border:1px solid var(--line);background:var(--surface);" onchange="pwUpdateExtraLora(${idx},'file',this.value)"><option value="">选择风格 LoRA...</option>${loras.map(l => `<option value="${esc(l.filename)}"${ex.file === l.filename ? ' selected' : ''} data-i18n-skip>${esc(l.filename)}</option>`).join('')}</select><input type="number" class="mono" step="0.1" min="0" max="2" value="${esc(ex.strength ?? 0.8)}" style="width:68px;padding:5px 6px;border-radius:8px;border:1px solid var(--line);background:var(--surface);" onchange="pwUpdateExtraLora(${idx},'strength',Number(this.value))" /><button type="button" class="pw-icon-btn danger" onclick="pwRemoveExtraLora(${idx})">移除</button></div>`).join('')}`;
    return `<div class="pw-parts-grid">${quickLoras.map(([val, name, desc, tag]) => {
      const on = s.loras.primary === val;
      return `<div class="pw-part-card ${on ? 'is-mounted' : ''} ${locked && val !== 'none' ? 'is-disabled' : ''}" onclick="${locked && val !== 'none' ? `toast('当前流派/底座已锁定禁用外挂 LoRA')` : `pwMountPart('loras','${esc(val)}')`}"><div class="pw-part-hd"><span class="pw-part-name">${esc(name)}</span><span class="pw-part-pill">${on ? '✓ 当前' : esc(tag)}</span></div><div class="pw-part-desc">${esc(desc)}</div></div>`;
    }).join('')}</div>${_pwAdvWrap('loras', adv)}`;
  }

  if (sel === 'upscale') {
    const pi = pwPluginInfo(s);
    const cards = [
      ...(t === 'image' ? [] : [['latent', '3d_conv_v1', '潜空间二采 · 3D-Conv', '自然质感二次放大，动作连贯稳健。', 'latent_upscaler_3d_conv'], ['latent', 'lms_v01', '潜空间二采 · LMS', '轮廓与纹理更锐利。', 'latent_upscaler_lms_v01'], ['latent', 'taomate_refvsr', '潜空间二采 · TaoMate 2K', '1~2 步原生 2K 潜空间精修放大。', 'latent_upscaler_taomate_refvsr']]),
      ['pixel', 'relayvsr', 'RelayVSR ×2 快速超分', '约 3 秒放大两倍，几乎不吃显存，日常首推。', 'relayvsr_x2_dit'],
      ['pixel', 'relayvsr-x4', 'RelayVSR ×4 四倍超分', '一步拉到 4K 级画质。', 'relayvsr_x4_dit'],
      ['pixel', 'seedvr2-3b', 'SeedVR2 3B 质感超分', '皮肤毛发质感更强，兼顾速度。', 'seedvr2_3b_dit'],
      ['pixel', 'seedvr2-7b', 'SeedVR2 7B 旗舰超分', '电影级极限锐度（建议大显存或分块）。', 'seedvr2_7b_sharp_dit'],
    ];
    const optRow = (pi.latentMounted || pi.pixelMounted) ? `<div class="pw-up-opt-row">${pi.latentMounted ? `<label class="pw-plug-chk"><input type="checkbox"${pi.latentActive ? ' checked' : ''} onchange="pwUpdateField('upscale','latent_enabled',this.checked)" /><span>默认对小白开启二采（取消则仅挂插件，小白按需打钩启用）</span></label>` : ''}${pi.pixelMounted ? `<label class="pw-plug-chk"><input type="checkbox"${pi.pixelActive ? ' checked' : ''} onchange="pwUpdateField('upscale','pixel_enabled',this.checked)" /><span>默认对小白开启超分（取消则仅挂插件，小白按需打钩启用）</span></label>` : ''}</div>` : '';
    const adv = `<div class="pw-knobs-grid">
      ${t !== 'image' && s.upscale.latent !== 'off' ? `${_pwField('二采倍率', `<select onchange="pwUpdateField('upscale','latent_scale',Number(this.value))">${_pwOpts([[1.25, '1.25×'], [1.5, '1.5×'], [2.0, '2.0×']], s.upscale.latent_scale)}</select>`)}${_pwField('二采模式', `<select onchange="pwUpdateField('upscale','latent_mode',this.value)">${_pwOpts([['split', '分段精修 (推荐)'], ['refine', '完整二采'], ['upscale_only', '仅放大']], s.upscale.latent_mode)}</select>`)}${_pwField(`<span>重绘幅度</span><span class="mono">${esc(Number(s.upscale.latent_denoise ?? 0.45).toFixed(2))}</span>`, `<input type="range" min="0.1" max="0.9" step="0.05" value="${esc(s.upscale.latent_denoise ?? 0.45)}" oninput="pwUpdateField('upscale','latent_denoise',Number(this.value))" />`)}` : ''}
      ${s.upscale.pixel !== 'off' ? `${_pwField(`<span>超分锐度</span><span class="mono">${esc(Number(s.upscale.pixel_detail ?? 1.0).toFixed(2))}</span>`, `<input type="range" min="0" max="1" step="0.05" value="${esc(s.upscale.pixel_detail ?? 1.0)}" oninput="pwUpdateField('upscale','pixel_detail',Number(this.value))" />`)}${_pwField('色彩修正', `<select onchange="pwUpdateField('upscale','pixel_color_fix',this.value)">${_pwOpts([['lab', '自然肤色 (默认)'], ['wavelet', 'Wavelet'], ['adain', 'AdaIN'], ['off', '关闭']], s.upscale.pixel_color_fix)}</select>`)}${_pwField('防爆分块', `<select onchange="pwUpdateField('upscale','pixel_tile',Number(this.value))">${_pwOpts([[0, '自动整帧'], [512, '512px (小显存推荐)'], [768, '768px (均衡)']], s.upscale.pixel_tile || 0)}</select>`)}` : ''}
      ${s.upscale.latent === 'off' && s.upscale.pixel === 'off' ? '<div class="pw-sec-hint">打开上方任意放大卡后，这里会出现倍率、锐度和分块微调选项。</div>' : ''}
    </div>`;
    return `${optRow}<div class="pw-parts-grid">${cards.map(([kind, val, name, desc, pkg]) => {
      const on = kind === 'latent' ? s.upscale.latent === val : s.upscale.pixel === val;
      const inst = _pwCatalogInstalled(pkg);
      const payload = `${kind}:${val}`;
      return `<div class="pw-part-card ${on ? 'is-mounted' : ''}" onclick="pwMountPart('upscale','${esc(payload)}')"><div class="pw-part-hd"><span class="pw-part-name">${esc(name)}</span><span class="pw-part-pill ${!on && inst === false ? 'miss' : ''}">${on ? '✓ 已挂载' : (inst === false ? '未下载' : '点击挂载')}</span></div><div class="pw-part-desc">${esc(desc)}</div></div>`;
    }).join('')}</div>${_pwAdvWrap('upscale', adv)}`;
  }

  const adv = `<div class="pw-knobs-grid">
    ${_pwField('显存驻留策略', `<select onchange="pwUpdateField('hardware','vram_policy',this.value)">${_pwOpts([['auto', '自动'], ['low_vram', '小显存防爆'], ['quality', '画质优先'], ['speed', '速度优先']], s.hardware.vram_policy)}</select>`)}
    ${_pwField('二采驻留位置', `<select onchange="pwUpdateField('hardware','refiner_residency',this.value)">${_pwOpts([['auto', '自动'], ['host', '卸载至内存']], s.hardware.refiner_residency)}</select>`)}
    ${t !== 'image' ? `${_pwField('视频编码器', `<select onchange="pwUpdateField('hardware','video_codec',this.value)">${_pwOpts([['auto', '自动'], ['h264_nvenc', '显卡硬编'], ['libx264', 'CPU 兜底']], s.hardware.video_codec)}</select>`)}${_pwField('原生声音', `<select onchange="pwUpdateField('hardware','audio_mode',this.value)">${_pwOpts([['generate', '生成原生声音'], ['forced', '继承原视频声音'], ['none', '静音省显存']], s.hardware.audio_mode)}</select>`)}` : ''}
    ${_pwField('元数据保存', `<select onchange="pwUpdateField('hardware','metadata_mode',this.value)">${_pwOpts([['embed', '内嵌进成品'], ['sidecar', '单独保存防止超长词报错'], ['none', '不保存']], s.hardware.metadata_mode)}</select>`)}
  </div>`;
  return `<div class="pw-parts-grid">
    <div class="pw-part-card ${s.hardware.vram_policy === 'auto' ? 'is-mounted' : ''}" onclick="pwMountPart('hardware','auto')"><div class="pw-part-hd"><span class="pw-part-name">自动分配显存</span><span class="pw-part-pill">${s.hardware.vram_policy === 'auto' ? '✓ 已启用' : '默认'}</span></div><div class="pw-part-desc">按本机显存自动匹配，大卡全速、小卡防爆。</div></div>
    <div class="pw-part-card ${s.hardware.vram_policy === 'low_vram' ? 'is-mounted' : ''}" onclick="pwMountPart('hardware','low_vram')"><div class="pw-part-hd"><span class="pw-part-name">🛡️ 8G–12G 强力防爆</span><span class="pw-part-pill">${s.hardware.vram_policy === 'low_vram' ? '✓ 已启用' : '省显存'}</span></div><div class="pw-part-desc">低显存流式加载并卸载至内存，稳稳不爆显存。</div></div>
    ${t !== 'image' ? `<div class="pw-part-card ${s.hardware.video_codec === 'h264_nvenc' ? 'is-mounted' : ''}" onclick="pwMountPart('hardware','nvenc')"><div class="pw-part-hd"><span class="pw-part-name">⚡ 显卡快速压片</span><span class="pw-part-pill">${s.hardware.video_codec === 'h264_nvenc' ? '✓ 已启用' : '推荐'}</span></div><div class="pw-part-desc">使用显卡硬件编码秒速输出视频，不卡电脑。</div></div>` : ''}
    <div class="pw-part-card ${s.hardware.metadata_mode === 'sidecar' ? 'is-mounted' : ''}" onclick="pwMountPart('hardware','sidecar')"><div class="pw-part-hd"><span class="pw-part-name">📄 超长词保护</span><span class="pw-part-pill">${s.hardware.metadata_mode === 'sidecar' ? '✓ 已启用' : '防报错'}</span></div><div class="pw-part-desc">长提示词单独存文件，避免系统报错。</div></div>
  </div>${_pwAdvWrap('hardware', adv)}`;
}

function _pwPlainConflictText(msg) {
  return String(msg || '').replace(/spark-warmup=[\d.]+/gi, '稀疏预热').replace(/O\(N²\)/g, '高显存').replace(/--[\w-]+/g, '').replace(/\s+/g, ' ').trim();
}

function _pwRenderHealthStripInner() {
  const health = _pwEvaluateConfigHealth(_pwState.slots);
  const plan = _pwState.previewPlan;
  const vp = plan?.vram_plan || {};
  const conflicts = plan?.conflicts || [];
  let statusCls = health.status === 'over' ? 'is-err' : (health.status === 'ok' ? 'is-ok' : 'is-warn');
  let pillTxt = health.status === 'ok' ? '🟢 可以稳跑' : (health.status === 'missing' ? `🟠 缺 ${health.missingCount} 个模型` : (health.status === 'over' ? '🔴 显存不足' : '🟡 显存偏紧'));
  if (vp.level === 'err') { statusCls = 'is-err'; pillTxt = '🔴 显存预警'; }
  else if (vp.level === 'warn' && statusCls === 'is-ok') { statusCls = 'is-warn'; pillTxt = '🟡 显存偏紧'; }
  const chainStr = health.stages.map(st => st.size).join(' ➔ ');
  const gpuShort = _pwDetectGpuTier().badge.split('·')[0].trim();
  const vramTxt = _pwState.previewLoading ? '正在体检本机显存...' : (vp.level === 'err' ? `${gpuShort} 显存可能不足，建议调低清晰度或开启防爆` : (vp.level === 'warn' ? `${gpuShort} 显存余量偏紧，建议留意或开启防爆` : `${gpuShort} 可以稳跑这套配置`));
  const canAutoTune = (health.ratio > 0.78 || vp.level === 'warn' || vp.level === 'err') && _pwState.slots.hardware.vram_policy !== 'low_vram';
  return `<div class="pw-hs-main"><span class="pw-health-pill ${statusCls === 'is-err' ? 'is-over' : (health.status === 'missing' ? 'is-missing' : (statusCls === 'is-warn' ? 'is-tight' : 'is-ok'))}">${esc(pillTxt)}</span><span class="pw-hs-item">${esc(vramTxt)}</span><span class="pw-hs-sep">｜</span><span class="pw-hs-item">输出 <b class="mono">${esc(chainStr)}</b></span><span class="pw-hs-sep">｜</span><span class="pw-hs-item">预计 <b class="mono">${esc(health.eta)}</b></span></div>
    <div class="pw-hs-ops">${health.missing ? `<button type="button" class="btn btn-sm" onclick="openModelsHighlight('${esc(health.missing.pkgId || '')}')">去模型管家补装</button>` : ''}${canAutoTune ? `<button type="button" class="btn btn-sm btn-blue" onclick="pwAutoTuneForGpu()">🛡️ 一键开启防爆</button>` : ''}</div>
    ${conflicts.length ? `<div class="pw-hs-conflicts">${conflicts.slice(0, 3).map((c, idx) => `<div class="pw-hs-citem ${c.severity === 'error' ? 'err' : ''}"><span>${c.severity === 'error' ? '⛔' : '⚠'} ${esc(_pwPlainConflictText(c.message))}</span>${c.fix_label && c.fix_patch ? `<button type="button" class="btn btn-sm" onclick="pwApplyPreviewFix(${idx})">${esc(c.fix_label)}</button>` : ''}</div>`).join('')}</div>` : ''}`;
}

function _pwUpdateHudDom() {
  const strip = document.getElementById('pwHealthStrip');
  if (strip) {
    const health = _pwEvaluateConfigHealth(_pwState.slots);
    const vpLevel = _pwState.previewPlan?.vram_plan?.level;
    const sCls = (health.status === 'over' || vpLevel === 'err') ? 'is-err' : ((health.status === 'ok' && vpLevel !== 'warn') ? 'is-ok' : 'is-warn');
    strip.className = `pw-health-strip ${sCls}`;
    strip.innerHTML = _pwRenderHealthStripInner();
  }
}

function _pwAllBuiltinTemplates() {
  return [..._PW_SCENE_CARDS, ...(_PW_EXTRA_TASK_CARDS.swap || []), ...(_PW_EXTRA_TASK_CARDS.image || [])];
}

function _pwTaskMeta(t) {
  if (t === 'swap') return { key: 'swap', icon: '🎭', title: '视频换人', shortTitle: '换人', desc: 'Ref2VA / Viggle 换人与视频编辑流水线' };
  if (t === 'image') return { key: 'image', icon: '🖼️', title: '超清生图', shortTitle: '生图', desc: '原生 H3-Image 2K–5K 大图与局部重绘流水线' };
  return { key: 'video', icon: '🎬', title: '视频生成', shortTitle: '视频', desc: '文生 / 单图 / 首尾帧 / 多图锁脸视频流水线' };
}

function _pwRenderConfigCard(item, isSaved, gpu, defId, showTaskTag, catLabel = '') {
  const t = isSaved ? (item.target_task || 'video') : (item.targetTask || 'video');
  const tMeta = _pwTaskMeta(t);
  const slots = isSaved ? _pwSlotsFromRecipe(item) : _pwResolveCardSlots(item);
  const pi = pwPluginInfo(slots);
  const health = _pwEvaluateConfigHealth(slots, item);
  const isDef = isSaved && defId === item.id;
  const kind = isSaved ? 'saved' : 'builtin';
  const name = isSaved ? item.name : item.title;
  const healthShort = health.status === 'ok' ? '🟢 可用' : (health.status === 'missing' ? `🟠 缺${health.missingCount}` : (health.status === 'over' ? '🔴 显存紧' : '🟡 偏紧'));
  const stepBrief = t === 'image' ? `${Number(slots.sampling.steps) || 6}步` : (slots.base.submode === 'viggle_swap' && slots.base.role_input_mode === 'blended_frame' ? '融图·锁0帧' : (slots.sampling.preset === 'czx15' ? '15步电影' : (slots.sampling.knots ? `${Math.max(1, slots.sampling.knots.split(',').length - 1)}步` : `${slots.sampling.steps || 6}步`)));
  const modeTag = t === 'video' ? ({ standard: '文生/单图', fl2va: '首尾帧', multiref: '锁脸·Ref2VA', extend: '续拍' }[slots.base.submode] || '') : '';
  const accelTag = [t !== 'image' && slots.sampling.spark_mode === 'off' ? 'Dense' : '', slots.base.attn_quant && slots.base.attn_quant !== 'auto' ? `Attn:${String(slots.base.attn_quant).toUpperCase()}` : ''].filter(Boolean).join('·');
  const varHtml = !isSaved && Array.isArray(item.variants) && item.variants.length ? item.variants.map(vid => { const vp = _pwSmpById(vid); return vp ? `<button type="button" class="pw-var-pill ${slots.sampling.preset === vid ? 'active' : ''}" onclick="event.stopPropagation();pwPickCardVariant('${esc(item.id)}','${esc(vid)}')">${esc(vp.pill || vp.badge)}</button>` : ''; }).join('') : '';
  const plugHtml = !isSaved
    ? [['latent', pi.latentMounted, pi.latentActive, '二采'], ['pixel', pi.pixelMounted, pi.pixelActive, '超分']].filter(x => x[1]).map(([k, , on, lbl]) => `<label class="pw-plug-chk${on ? ' is-on' : ''}" onclick="event.stopPropagation()"><input type="checkbox"${on ? ' checked' : ''} onchange="pwToggleCardPlugin('${esc(item.id)}','${k}')" /><span>${lbl}</span></label>`).join('')
    : [[pi.latentMounted, '二采'], [pi.pixelMounted, '超分'], [pi.allowVariants.length > 1, '多档']].filter(x => x[0]).map(([, lbl]) => `<span class="pw-plug-badge">${lbl}</span>`).join('');
  const catHtml = catLabel ? `<span class="pw-cat-inline">${esc(catLabel)}</span>` : '';
  const ctrlRow = (catHtml || varHtml || plugHtml) ? `<div class="pw-card-controls">${catHtml}${varHtml}${plugHtml}</div>` : '';
  return `<article class="pw-cfg-card ${isSaved ? 'is-mine' : 'is-official'} ${isDef ? 'is-default' : ''}">
    <div class="pw-cfg-top"><div class="pw-cfg-title" title="${esc(name)}">${isDef ? '★ ' : ''}${esc(name)}</div><span class="pw-health-pill ${health.cls}">${esc(healthShort)}</span></div>
    <div class="pw-cfg-desc" title="${esc(item.desc || '')}">${showTaskTag ? `<span class="pw-task-inline">${tMeta.icon} ${esc(tMeta.shortTitle)}</span>` : ''}${esc(item.desc || '全链路配置方案')}</div>
    ${ctrlRow}
    <div class="pw-cfg-spec">${[modeTag, stepBrief, accelTag, health.finalSize, health.eta].filter(Boolean).map(x => esc(x)).join(' · ')}</div>
    ${health.missing ? `<button type="button" class="pw-cfg-miss" onclick="openModelsHighlight('${esc(health.missing.pkgId || '')}')">⚠ ${esc(_pwShortMissLabel(health.missing))} · 补装</button>` : ''}
    <div class="pw-cfg-foot"><button type="button" class="btn btn-sm btn-blue pw-cfg-use" onclick="pwUsePresetFromList('${kind}','${esc(item.id)}')">▶ 使用</button><button type="button" class="btn btn-sm pw-cfg-edit" onclick="pwEditPresetFromList('${kind}','${esc(item.id)}')">编辑</button><button type="button" class="btn btn-sm pw-cfg-exp" title="导出 .tela-preset.json 配置分享卡" onclick="pwExportRecipeById('${esc(item.id)}')">📤 导出</button><details class="pw-more-menu"><summary title="更多操作" aria-label="更多操作">···</summary><div class="pw-more-pop">${isSaved ? `<button type="button" onclick="pwToggleDefaultRecipe('${esc(item.id)}')">${isDef ? '取消启动默认' : '设为启动默认'}</button>` : ''}<button type="button" onclick="pwDuplicatePreset('${kind}','${esc(item.id)}')">${isSaved ? '复制配置' : '复制一份另存'}</button><button type="button" onclick="pwExportRecipeById('${esc(item.id)}')">导出分享文件</button>${isSaved ? `<button type="button" class="danger" onclick="pwDeleteSavedRecipe('${esc(item.id)}')">删除配置</button>` : ''}</div></details></div>
  </article>`;
}

function _pwRenderListView() {
  const gpu = _pwDetectGpuTier(), defId = _pwGetStorage(_PW_DEFAULT_RECIPE_KEY) || '';
  const allSaved = _pwGetRecipes().filter(r => !r.builtin), allBuiltins = _pwAllBuiltinTemplates();
  const f = _pwState.listFilter || 'video', sf = _pwState.listSubFilter || 'all';
  const matchTask = (it, sv) => f === 'all' || (sv ? (it.target_task || 'video') : (it.targetTask || 'video')) === f;
  const matchCat = it => sf === 'all' || f === 'all' || _pwInferCategory(it) === sf;
  const savedList = allSaved.filter(r => matchTask(r, true) && matchCat(r)), builtinList = allBuiltins.filter(c => matchTask(c, false) && matchCat(c));
  const countFor = k => k === 'all' ? allSaved.length + allBuiltins.length : allSaved.filter(r => (r.target_task || 'video') === k).length + allBuiltins.filter(c => (c.targetTask || 'video') === k).length;
  const importTask = f === 'all' ? (['swap', 'video', 'image'].includes(store.task) ? store.task : 'video') : f;
  const groups = _PW_CAT_GROUPS[f] || [];
  const activeGrp = sf !== 'all' ? groups.find(g => g.id === sf) : null;
  const catLblFor = c => (f !== 'all' && sf === 'all' && groups.length) ? (groups.find(g => g.id === _pwInferCategory(c))?.label || '') : '';
  const builtinsHtml = `${activeGrp ? `<div class="pw-cat-active-hint">${esc(activeGrp.label)} · ${esc(activeGrp.hint)}</div>` : ''}<div class="pw-card-grid">${builtinList.map(c => _pwRenderConfigCard(c, false, gpu, defId, f === 'all', catLblFor(c))).join('')}</div>`;
  return `<section class="pw-center-head"><div class="pw-center-head-top"><div class="pw-head-l"><div class="pw-title-badge" data-i18n-skip>⚡</div><div><div class="pw-head-title"><span>配置中心</span><span class="pw-exp-tag">实验模式</span></div><div class="pw-head-sub">实验性功能：按场景挑配置直接用，支持一键导出分享与导入复用，每张卡已帮你检查本机能不能跑</div></div></div><div class="pw-head-r"><button type="button" class="btn" onclick="closePresetWorkshop()">← 返回创作</button></div></div><div class="pw-hw-strip"><div class="pw-hw-strip-l"><span class="pw-gpu-pill" title="${esc(gpu.shortHint)}"><span>🩺 本机算力：</span><span class="pw-gpu-tier">${esc(gpu.badge)}</span></span><span class="pw-hw-model-txt">${esc(_pwInstalledModelSummary())}</span></div><div class="pw-hw-strip-r"><button type="button" class="btn btn-sm" onclick="openModal('modelsModal')">模型管家</button></div></div></section>
    <section class="pw-list-toolbar"><div class="pw-filter-tabs" role="tablist" aria-label="按任务筛选配置">${[['video', '🎬 视频生成'], ['swap', '🎭 视频换人'], ['image', '🖼️ 超清生图'], ['all', '全部']].map(([k, lbl]) => `<button type="button" role="tab" aria-selected="${f === k ? 'true' : 'false'}" class="pw-filter-tab ${f === k ? 'active' : ''}" onclick="pwSetListFilter('${k}')"><span>${esc(lbl)}</span><span class="pw-filter-cnt mono">${countFor(k)}</span></button>`).join('')}</div><div class="pw-toolbar-ops"><button type="button" class="btn btn-sm btn-blue" onclick="pwStartNewPreset('${f}')">+ 新建配置</button><button type="button" class="btn btn-sm" onclick="pwOpenUniversalImporter('${importTask}')">📥 导入配置</button><button type="button" class="btn btn-sm" onclick="pwExportMyBundle()">📤 导出配置</button></div></section>
    ${f === 'video' ? `<div class="pw-subfilter-row"><button type="button" class="pw-subfilter-pill ${sf === 'all' ? 'active' : ''}" onclick="pwSetListSubFilter('all')">全部分类</button>${groups.map(g => `<button type="button" class="pw-subfilter-pill ${sf === g.id ? 'active' : ''}" onclick="pwSetListSubFilter('${g.id}')">${esc(g.label)}</button>`).join('')}</div>` : ''}
    <div class="pw-dual-layout">
      <section class="pw-list-section pw-zone-panel pw-zone-mine">
        <div class="pw-zone-hd"><span class="pw-zone-badge is-mine">📁 我的配置 (${savedList.length})</span><span class="pw-sec-hint">新手/专业同步</span></div>
        ${savedList.length ? `<div class="pw-mine-stack">${savedList.map(r => _pwRenderConfigCard(r, true, gpu, defId, f === 'all')).join('')}</div>` : `<div class="pw-empty-banner"><span>暂无自建配置，可从右侧官方预设点「编辑」另存，或直接新建 / 导入。</span><div style="display:flex;gap:6px;"><button type="button" class="btn btn-sm btn-blue" onclick="pwStartNewPreset('${f}')">+ 新建</button><button type="button" class="btn btn-sm" onclick="pwOpenUniversalImporter('${importTask}')">📥 导入</button></div></div>`}
      </section>
      <section class="pw-list-section pw-zone-panel pw-zone-official">
        <div class="pw-zone-hd"><span class="pw-zone-badge is-official">✨ 官方预设 (${builtinList.length})</span><span class="pw-sec-hint">点「编辑」可改注意力、稀疏加速与每步细节</span></div>
        ${builtinsHtml}
      </section>
    </div>`;
}

function _pwRenderEditorView() {
  const s = _pwState.slots;
  const t = s.base.target_task || 'video';
  const tMeta = _pwTaskMeta(t);
  const selMeta = _PW_SLOTS_META.find(m => m.key === _pwState.selectedSlot) || _PW_SLOTS_META[0];
  const bonusCnt = (s.bonus.controlnet && s.bonus.controlnet !== 'off' ? 1 : 0) + (s.bonus.refmod ? 1 : 0) + (s.bonus.inpaint ? 1 : 0);
  const isNew = _pwState.editorMode === 'new';
  const isEditSaved = _pwState.editorMode === 'edit_saved';
  const modeBadge = isEditSaved ? '编辑我的配置' : (isNew ? '新建配置' : '官方预设 · 可另存');
  const health = _pwEvaluateConfigHealth(s);
  const vpLevel = _pwState.previewPlan?.vram_plan?.level;
  const hsCls = (health.status === 'over' || vpLevel === 'err') ? 'is-err' : ((health.status === 'ok' && vpLevel !== 'warn') ? 'is-ok' : 'is-warn');

  const topbar = `
    <section class="pw-editor-bar">
      <div class="pw-editor-bar-l">
        <button type="button" class="btn btn-sm" onclick="pwBackToList()">← 返回</button>
        ${_pwState.newTaskPicked ? `<input type="text" id="pwInlineTitle" class="pw-inline-title" value="${esc(_pwState.editorTitle || '')}" placeholder="给这套配置起个名字..." oninput="pwSetEditorTitle(this.value)" aria-label="配置名称" /><span class="pw-editor-mode-badge">${esc(modeBadge)}</span>` : `<span class="pw-head-title" style="font-size:15px;">新建配置</span>`}
      </div>
      ${_pwState.newTaskPicked ? `<div class="pw-editor-bar-r">
        ${isNew ? `<div class="pw-editor-task-seg" role="tablist" aria-label="切换任务类型">${['video', 'swap', 'image'].map(k => `<button type="button" role="tab" aria-selected="${t === k ? 'true' : 'false'}" class="pw-editor-task-btn ${t === k ? 'active' : ''}" onclick="pwSetTargetTask('${k}')">${_pwTaskMeta(k).icon} ${esc(_pwTaskMeta(k).shortTitle)}</button>`).join('')}</div>` : `<span class="pw-task-mini pw-task-mini-lg">${tMeta.icon} ${esc(tMeta.title)}</span>`}
        <button type="button" class="btn btn-sm" onclick="pwQuickSaveFromEditor(${isEditSaved ? 'false' : 'true'})">💾 保存</button>
        <button type="button" class="btn btn-sm" onclick="pwExportCurrentJson()">📤 导出</button>
        <button type="button" class="btn btn-sm btn-blue pw-btn-apply-sm" onclick="pwApplyAndGo()">⚡ 使用此配置</button>
        <details class="pw-more-menu"><summary title="更多操作" aria-label="更多操作">···</summary><div class="pw-more-pop">
          ${isEditSaved ? `<button type="button" onclick="pwQuickSaveFromEditor(true)">另存为新副本</button><button type="button" onclick="pwOpenSaveModal('${esc(_pwState.activeSavedId)}')">编辑备注与分类</button>` : ''}
          <button type="button" onclick="pwExportCurrentJson()">导出分享文件</button>
        </div></details>
      </div>` : ''}
    </section>`;

  if (isNew && !_pwState.newTaskPicked) {
    return `${topbar}
    <section class="pw-panel-card pw-new-picker">
      <div class="pw-new-picker-hd"><div class="pw-new-picker-title">先选一下：这套新配置准备用来做什么？</div><div class="pw-head-sub">选好任务类型后，下方就会展开对应的 5 步装配插槽</div></div>
      <div class="pw-task-hero pw-task-hero-picker">${['video', 'swap', 'image'].map(k => { const m = _pwTaskMeta(k); return `<button type="button" class="pw-task-card pw-picker-card" onclick="pwPickNewTask('${k}')"><span class="pw-task-ico">${m.icon}</span><span class="pw-task-body"><span class="pw-task-title"><span>${esc(m.title)}</span><span class="pw-task-cnt">选择 ➔</span></span><span class="pw-task-desc">${esc(m.desc)}</span></span></button>`; }).join('')}</div>
    </section>`;
  }

  return `${topbar}
    <section class="pw-board-shell">
      <div class="pw-board-hd">
        <span class="pw-board-step-title">点任意一步即可在下方修改</span>
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          <div class="pw-board-legend"><span><i class="pw-leg-dot on"></i>彩色=已开启</span><span><i class="pw-leg-dot off"></i>暗灰=未开启</span><span><i class="pw-leg-dot warn"></i>琥珀=缺模型</span></div>
          <button type="button" class="pw-bonus-toggle ${_pwState.bonusOpen ? 'open' : ''}" onclick="pwToggleBonusDock()"><span>${_pwState.bonusOpen ? '▾ 收起扩展' : '+ 更多扩展'}</span>${bonusCnt ? `<span class="pw-chip" style="background:#0284C7;border-color:#38BDF8;color:#fff;">已开 ${bonusCnt}</span>` : ''}</button>
        </div>
      </div>
      ${_pwState.guardNotices.length ? `<div class="pw-guard-banner"><span>🛡️ 自动防冲突：</span><span>${esc(_pwState.guardNotices.join(' '))}</span></div>` : ''}
      <div class="pw-board-stage">
        ${_pwRenderEnergyConduits()}
        <div class="pw-slots-row">${_PW_SLOTS_META.map(meta => {
          const mounted = _pwIsSlotMounted(meta.key);
          const sum = _pwSlotSummary(meta.key);
          const miss = _pwCheckSlotMissing(meta.key);
          return `<div class="pw-slot ${mounted ? 'is-mounted' : 'is-empty'} ${_pwState.selectedSlot === meta.key ? 'is-selected' : ''} ${_pwState.snapSlot === meta.key ? 'is-snap' : ''}" data-slot="${esc(meta.key)}" onclick="pwSelectSlot('${esc(meta.key)}')" ondragover="pwOnSlotDragOver(event,'${esc(meta.key)}')" ondragleave="pwOnSlotDragLeave(event)" ondrop="pwOnSlotDrop(event,'${esc(meta.key)}')">
            <div class="pw-slot-hd"><span class="pw-slot-k"><span class="pw-led"></span>${esc(meta.num)}. ${esc(meta.title)}</span><div style="display:flex;align-items:center;gap:4px;"><span class="pw-slot-state-tag">${mounted ? '已开启' : '未开启'}</span>${(!meta.required && mounted) ? `<button type="button" class="pw-slot-eject" title="关闭此步" onclick="event.stopPropagation();pwEjectSlot('${esc(meta.key)}')">✕</button>` : ''}</div></div>
            <div class="pw-slot-main">${esc(sum.main)}</div>
            <div class="pw-slot-sub">${esc(sum.sub)}</div>
            ${sum.chips.length ? `<div class="pw-slot-chips">${sum.chips.map(c => `<span class="pw-slot-chip mono">${esc(c)}</span>`).join('')}</div>` : ''}
            ${miss ? `<button type="button" class="pw-miss-chip" onclick="event.stopPropagation();openModelsHighlight('${esc(miss.pkgId)}')">⚠ ${esc(_pwShortMissLabel(miss))}</button>` : ''}
          </div>`;
        }).join('')}</div>
      </div>
      ${_pwState.bonusOpen ? `<div class="pw-bonus-drawer">
        <div class="pw-bonus-card ${s.bonus.controlnet && s.bonus.controlnet !== 'off' ? 'is-on' : ''}" onclick="pwToggleBonus('controlnet')"><div class="pw-bonus-card-hd"><span>🦴 ControlNet 骨骼/深度控动作</span><span>${s.bonus.controlnet && s.bonus.controlnet !== 'off' ? '✓ 已挂载' : '未挂'}</span></div><div class="pw-bonus-card-desc">挂上 Fun ControlNet-Union v2，用深度图或骨骼动画精准锁定动作构图。</div></div>
        <div class="pw-bonus-card ${s.bonus.refmod ? 'is-on' : ''}" onclick="pwToggleBonus('refmod')"><div class="pw-bonus-card-hd"><span>🎭 RefMod 参考图修饰</span><span>${s.bonus.refmod ? '✓ 已挂载' : '未挂'}</span></div><div class="pw-bonus-card-desc">启用固定角色/物体修饰锚点，让多镜头主体长相与道具高度一致。</div></div>
        <div class="pw-bonus-card ${s.bonus.inpaint ? 'is-on' : ''}" onclick="pwToggleBonus('inpaint')"><div class="pw-bonus-card-hd"><span>🖌️ 局部重绘 / 视频换人</span><span>${s.bonus.inpaint ? '✓ 已挂载' : '未挂'}</span></div><div class="pw-bonus-card-desc">一键切入遮罩局部重绘模式，定点修改画面人物服装或瑕疵区域。</div></div>
      </div>` : ''}
    </section>

    <section class="pw-panel-card pw-parts-full">
      <div class="pw-sec-hd"><span class="pw-sec-title" style="color:${esc(selMeta.accent)};">第 ${esc(selMeta.num)} 步 · ${esc(selMeta.title)}</span><span class="pw-sec-hint">点卡片即可选中，小白不用展开专业参数</span></div>
      ${_pwRenderPartsBin()}
    </section>

    <section class="pw-health-strip ${hsCls}" id="pwHealthStrip" aria-live="polite">${_pwRenderHealthStripInner()}</section>`;
}

export function renderPresetWorkshop() {
  _pwEnsureGlobalModals();
  const root = document.getElementById('presetWorkshopView');
  if (!root) return;
  _pwEnforceFoolproofing();
  root.innerHTML = _pwState.view === 'editor' ? _pwRenderEditorView() : _pwRenderListView();
}

/* ================= NAVIGATION, PRO CAPTURE & UNIVERSAL IMPORTER ================= */

export function openPresetWorkshop(preferredTask = '', entryView = 'list') {
  _pwState.returnMode = store.mode === 'pro' ? 'pro' : 'beginner';
  _pwState.open = true;
  if (entryView === 'new') {
    pwStartNewPreset(preferredTask || 'all', true);
  } else if (entryView === 'edit') {
    _pwHydrateFromWorkspace(preferredTask || store.task);
    _pwState.view = 'editor';
    _pwState.newTaskPicked = true;
    const saved = _pwGetRecipes().find(r => r.id === _pwState.activeSavedId);
    const tpl = _pwAllBuiltinTemplates().find(c => c.id === _pwState.activeSceneId);
    _pwState.editorMode = saved ? 'edit_saved' : (tpl ? 'view_builtin' : 'new');
    _pwState.editorTitle = saved?.name || tpl?.title || '';
  } else {
    _pwState.view = 'list';
    _pwState.listFilter = ['swap', 'video', 'image'].includes(preferredTask) ? preferredTask : (['swap', 'video', 'image'].includes(store.task) ? store.task : 'video');
    _pwState.listSubFilter = 'all';
  }
  document.getElementById('beginnerView')?.classList?.add('hidden');
  document.getElementById('proView')?.classList?.add('hidden');
  document.getElementById('presetWorkshopView')?.classList?.remove('hidden');
  document.getElementById('btnOpenWorkshop')?.classList?.add('active'); document.body?.classList?.add('pw-open');
  renderPresetWorkshop();
  if (_pwState.view === 'editor' && _pwState.newTaskPicked) _pwScheduleLiveHudPreview(true);
  syncLayoutStickyOffsets();
  try { window.scrollTo?.({ top: 0, behavior: 'instant' }); } catch {}
}

export function closePresetWorkshop(opts = {}) {
  _pwState.open = false;
  document.getElementById('presetWorkshopView')?.classList?.add('hidden');
  document.getElementById('btnOpenWorkshop')?.classList?.remove('active'); document.body?.classList?.remove('pw-open');
  if (!opts.skipRestoreView) {
    document.getElementById('beginnerView')?.classList?.toggle('hidden', store.mode !== 'beginner');
    document.getElementById('proView')?.classList?.toggle('hidden', store.mode !== 'pro');
    invokeAction('renderBeginnerPresetDocks');
    syncLayoutStickyOffsets();
  }
}

export function togglePresetWorkshop() { _pwState.open ? closePresetWorkshop() : openPresetWorkshop(); }
export function pwSelectSlot(slotKey) { _pwState.selectedSlot = slotKey; renderPresetWorkshop(); }
export function pwSetListFilter(filter) { _pwState.listFilter = ['all', 'swap', 'video', 'image'].includes(filter) ? filter : 'video'; _pwState.listSubFilter = 'all'; renderPresetWorkshop(); }
export function pwSetListSubFilter(sub) { _pwState.listSubFilter = sub || 'all'; renderPresetWorkshop(); }
export function pwToggleAdvFold(slotKey, isOpen) { if (slotKey && _pwState.advOpen) _pwState.advOpen[slotKey] = !!isOpen; }
export function pwSetEditorTitle(val) { _pwState.editorTitle = String(val ?? ''); }

export function pwBackToList() {
  clearTimeout(_pwState.previewTimer);
  _pwState.previewAbort?.abort?.();
  _pwState.view = 'list';
  renderPresetWorkshop();
  syncLayoutStickyOffsets();
  try { window.scrollTo?.({ top: 0, behavior: 'instant' }); } catch {}
}

function _pwInitBlankSlotsForTask(t) {
  if (t === 'image') return _pwMakeSlots({ base: { target_task: 'image', submode: 'standard', prefer_role: 'image', aspect: '9:16', mp: '4mp' }, sampling: { preset: 'image_native', sampler: 'auto', steps: 6, knots: '' }, loras: { primary: 'none' }, hardware: { audio_mode: 'none' } });
  if (t === 'swap') return _pwMakeSlots({ base: { target_task: 'swap', submode: 'ref2va', prefer_role: 'ref2va', aspect: 'auto', mp: '0.98' } });
  return _pwMakeSlots({ base: { target_task: 'video', submode: 'standard', prefer_role: 'auto_submode', aspect: '16:9', mp: '0.98' } });
}

export function pwStartNewPreset(filterOrTask = 'all', skipRender = false) {
  const known = ['swap', 'video', 'image'].includes(filterOrTask);
  Object.assign(_pwState, { view: 'editor', editorMode: 'new', activeSavedId: '', activeSceneId: '', selectedSlot: 'base', editorTitle: '', previewPlan: null, newTaskPicked: known });
  if (known) _pwState.slots = _pwInitBlankSlotsForTask(filterOrTask);
  if (!skipRender) {
    renderPresetWorkshop();
    if (_pwState.newTaskPicked) _pwScheduleLiveHudPreview(true);
    try { window.scrollTo?.({ top: 0, behavior: 'instant' }); } catch {}
  }
}

export function pwPickNewTask(taskKey) {
  if (!['swap', 'video', 'image'].includes(taskKey)) return;
  Object.assign(_pwState, { slots: _pwInitBlankSlotsForTask(taskKey), newTaskPicked: true, editorMode: 'new', selectedSlot: 'base', activeSavedId: '', activeSceneId: '' });
  renderPresetWorkshop(); _pwScheduleLiveHudPreview(true);
}

export function pwPickCardVariant(cardId, variantId) {
  const tpl = _pwAllBuiltinTemplates().find(c => c.id === cardId); if (!tpl) return;
  _pwState.cardOverrides[cardId] = { ...(_pwState.cardOverrides[cardId] || {}), variantId };
  renderPresetWorkshop();
}

export function pwToggleCardPlugin(cardId, key) {
  const tpl = _pwAllBuiltinTemplates().find(c => c.id === cardId); if (!tpl) return;
  const cur = pwPluginInfo(_pwResolveCardSlots(tpl));
  const ov = { ...(_pwState.cardOverrides[cardId] || {}) };
  if (key === 'latent') ov.latentOn = !cur.latentActive;
  else if (key === 'pixel') ov.pixelOn = !cur.pixelActive;
  _pwState.cardOverrides[cardId] = ov;
  renderPresetWorkshop();
}

export function pwEditPresetFromList(kind, id) {
  if (kind === 'saved') {
    const rec = _pwGetRecipes().find(r => r.id === id); if (!rec) return;
    _pwHydrateFromRecipe(rec); Object.assign(_pwState, { activeSavedId: rec.id, activeSceneId: '', editorMode: 'edit_saved', editorTitle: rec.name || '' });
  } else {
    const tpl = _pwAllBuiltinTemplates().find(c => c.id === id); if (!tpl) return;
    _pwState.slots = _pwResolveCardSlots(tpl); _pwEnforceFoolproofing();
    Object.assign(_pwState, { activeSceneId: tpl.id, activeSavedId: '', editorMode: 'view_builtin', editorTitle: tpl.title || '' });
  }
  Object.assign(_pwState, { newTaskPicked: true, selectedSlot: 'base', view: 'editor', previewPlan: null });
  renderPresetWorkshop(); _pwScheduleLiveHudPreview(true);
  try { window.scrollTo?.({ top: 0, behavior: 'instant' }); } catch {}
}

export function pwDuplicatePreset(kind, id) {
  const src = kind === 'saved' ? _pwGetRecipes().find(r => r.id === id) : _pwAllBuiltinTemplates().find(c => c.id === id);
  if (!src) return;
  _pwState.slots = kind === 'saved' ? _pwSlotsFromRecipe(src) : _pwResolveCardSlots(src); _pwEnforceFoolproofing();
  Object.assign(_pwState, { editorTitle: `${src.name || src.title}（副本）`, activeSavedId: '', activeSceneId: '', editorMode: 'new', newTaskPicked: true, selectedSlot: 'base', view: 'editor', previewPlan: null });
  renderPresetWorkshop(); _pwScheduleLiveHudPreview(true);
  toast('已复制为新草稿，修改后点「保存」即可');
}

export function pwUsePresetFromList(kind, id) {
  if (kind === 'saved') {
    const rec = _pwGetRecipes().find(r => r.id === id); if (!rec) return;
    _pwHydrateFromRecipe(rec); _pwState.activeSavedId = rec.id; _pwState.activeSceneId = '';
  } else {
    const tpl = _pwAllBuiltinTemplates().find(c => c.id === id); if (!tpl) return;
    _pwState.slots = _pwResolveCardSlots(tpl); _pwEnforceFoolproofing();
    _pwState.activeSceneId = tpl.id; _pwState.activeSavedId = '';
  }
  return pwApplyAndGo();
}

export function pwAutoTuneForGpu() {
  const s = _pwState.slots;
  s.hardware.vram_policy = 'low_vram';
  s.hardware.refiner_residency = 'host';
  s.hardware.preload_codecs = 'off';
  s.hardware.metadata_mode = 'sidecar';
  if (s.upscale.pixel && s.upscale.pixel !== 'off' && !s.upscale.pixel_tile) s.upscale.pixel_tile = 512;
  if (s.base.target_task !== 'image' && Number(s.base.mp || 0.98) > 0.7) s.base.mp = '0.5';
  renderPresetWorkshop(); _pwScheduleLiveHudPreview(true);
  toast('已开启防爆保护并调低显存占用');
}

export async function pwQuickSaveFromEditor(asCopy = false) {
  _pwEnforceFoolproofing();
  const compiled = _pwCompileToV2Payload();
  const tMeta = _pwTaskMeta(compiled.target_task);
  const inlineVal = (document.getElementById('pwInlineTitle')?.value ?? _pwState.editorTitle ?? '').trim();
  const existing = (!asCopy && _pwState.editorMode === 'edit_saved' && _pwState.activeSavedId) ? _pwGetRecipes().find(r => r.id === _pwState.activeSavedId) : null;
  let name = inlineVal || (existing ? existing.name : `${tMeta.title}配置 #${_pwGetRecipes().filter(r => !r.builtin).length + 1}`);
  if (asCopy && _pwState.editorMode === 'view_builtin' && !inlineVal.includes('定制') && !inlineVal.includes('副本')) {
    const tpl = _pwAllBuiltinTemplates().find(c => c.id === _pwState.activeSceneId);
    if (tpl && name === tpl.title) name = `${tpl.title}（我的副本）`;
  }
  const desc = existing?.desc || `${_pwSlotSummary('base').main} · ${_pwSlotSummary('sampling').main}`;
  try {
    const res = await callApiJson('/api/recipes', {
      method: 'POST',
      body: JSON.stringify({
        id: existing ? existing.id : '', name, desc,
        author: existing?.author || '', origin: existing?.origin || 'workshop',
        badge: existing?.badge || '配置中心 v2', source: existing?.source || 'workshop',
        schema_version: 2, target_task: compiled.target_task,
        category: existing?.category || _pwInferCategory({ target_task: compiled.target_task, slots: compiled.slots, params: compiled.params }),
        recommended_vram_gb: compiled.recommended_vram_gb,
        scene_tags: Array.isArray(existing?.scene_tags) ? existing.scene_tags : [tMeta.title, '配置中心'],
        required_models: compiled.required_models, slots: compiled.slots, params: compiled.params,
      }),
    });
    store.recipes = res.recipes || []; globalThis.recipes = store.recipes;
    _pwState.activeSavedId = res.recipe?.id || ''; _pwState.activeSceneId = '';
    _pwState.editorMode = 'edit_saved'; _pwState.editorTitle = res.recipe?.name || name;
    if (res.recipe) _pwSyncActivePresetsAfterSave(res.recipe);
    renderRecipePills(); invokeAction('renderBeginnerPresetDocks'); pwSyncProPresetBars();
    if (_pwState.open) renderPresetWorkshop();
    toast(existing ? `已保存并同步：${name}` : `已保存到配置列表：${name}`);
  } catch (err) { toast('保存失败：' + (err?.message || err)); }
}

export function pwSetTargetTask(nextTask) {
  if (!['video', 'image', 'swap'].includes(nextTask)) return;
  const s = _pwState.slots;
  s.base.target_task = nextTask;
  if (nextTask === 'image') { s.base.submode = 'standard'; s.base.prefer_role = 'image'; s.base.aspect = '9:16'; s.base.mp = '4mp'; s.sampling.preset = 'image_native'; s.sampling.steps = 6; s.sampling.sampler = 'auto'; s.sampling.knots = ''; s.sampling.shift = ''; s.loras.primary = 'none'; s.hardware.audio_mode = 'none'; }
  else if (nextTask === 'swap') { s.base.submode = 'ref2va'; s.base.prefer_role = 'ref2va'; s.base.aspect = 'auto'; s.base.mp = '0.98'; s.hardware.audio_mode = 'generate'; }
  else { s.base.submode = 'standard'; s.base.prefer_role = 'auto_submode'; s.base.aspect = '16:9'; s.base.mp = '0.98'; s.hardware.audio_mode = 'generate'; }
  _pwState.selectedSlot = 'base'; _pwState.activeSceneId = ''; _pwState.activeSavedId = '';
  renderPresetWorkshop(); _pwScheduleLiveHudPreview(true);
}

export function pwMountPart(slotKey, value) {
  const s = _pwState.slots;
  _pwState.activeSceneId = ''; _pwState.activeSavedId = '';
  if (slotKey === 'base') {
    if (value === 'viggle_blend') { s.base.submode = 'viggle_swap'; s.base.prefer_role = 'viggle_swap'; s.base.role_input_mode = 'blended_frame'; s.base.pins = '0'; s.base.keyframe_until = 0.9; s.loras.primary = 'none'; }
    else if (value === 'viggle_swap') { s.base.submode = 'viggle_swap'; s.base.prefer_role = 'viggle_swap'; s.base.role_input_mode = 'character'; s.base.pins = ''; s.loras.primary = 'none'; }
    else {
      s.base.submode = value;
      if (value === 'extend') s.base.aspect = 'auto';
      else if (s.base.target_task === 'video' && s.base.aspect === 'auto') s.base.aspect = '16:9';
      s.base.prefer_role = value === 'multiref' ? 'ref2va' : (value === 'fl2va' ? 'fl2va' : 'auto_submode');
      if (s.base.target_task === 'swap') { s.base.role_input_mode = 'character'; s.base.pins = ''; }
    }
    s.bonus.inpaint = value === 'inpaint';
  } else if (slotKey === 'sampling') {
    const pr = _pwSmpById(value);
    if (pr) {
      const keepAv = (s.sampling.allow_variants || []).length > 1 ? _pwVariantFamilyFor(pr.id) : [];
      Object.assign(s.sampling, _pwSmpOv(pr.id), { allow_variants: keepAv });
      s.loras.primary = pr.lora; s.loras.primary_strength = 1.0;
    }
  } else if (slotKey === 'loras') {
    s.loras.primary = value;
    if (value === 'none') { s.loras.secondary = ''; s.loras.extra = []; }
  } else if (slotKey === 'upscale') {
    const [kind, val] = String(value).split(':');
    if (kind === 'latent') { if (s.upscale.latent === val) { s.upscale.latent = 'off'; s.upscale.latent_enabled = false; } else { s.upscale.latent = val; s.upscale.latent_enabled = true; } }
    else if (kind === 'pixel') { if (s.upscale.pixel === val) { s.upscale.pixel = 'off'; s.upscale.pixel_enabled = false; } else { s.upscale.pixel = val; s.upscale.pixel_enabled = true; s.upscale.pixel_scale = val === 'relayvsr-x4' ? 4.0 : 2.0; } }
  } else if (slotKey === 'hardware') {
    if (value === 'auto') { s.hardware.vram_policy = 'auto'; s.hardware.refiner_residency = 'auto'; }
    else if (value === 'low_vram') { s.hardware.vram_policy = 'low_vram'; s.hardware.refiner_residency = 'host'; if (s.upscale.pixel !== 'off' && !s.upscale.pixel_tile) s.upscale.pixel_tile = 512; }
    else if (value === 'nvenc') s.hardware.video_codec = s.hardware.video_codec === 'h264_nvenc' ? 'auto' : 'h264_nvenc';
    else if (value === 'sidecar') s.hardware.metadata_mode = s.hardware.metadata_mode === 'sidecar' ? 'embed' : 'sidecar';
  }
  _pwState.selectedSlot = slotKey; _pwState.snapSlot = slotKey;
  renderPresetWorkshop(); _pwScheduleLiveHudPreview();
  setTimeout(() => { _pwState.snapSlot = ''; }, 460);
}

export function pwEjectSlot(slotKey) {
  if (slotKey === 'loras') { _pwState.slots.loras.primary = 'none'; _pwState.slots.loras.secondary = ''; _pwState.slots.loras.extra = []; }
  else if (slotKey === 'upscale') { _pwState.slots.upscale.latent = 'off'; _pwState.slots.upscale.latent_enabled = false; _pwState.slots.upscale.pixel = 'off'; _pwState.slots.upscale.pixel_enabled = false; }
  _pwState.activeSceneId = ''; renderPresetWorkshop(); _pwScheduleLiveHudPreview();
  toast('已拔下该插槽模块，回到空槽直跳过状态');
}

export function pwUpdateField(slotKey, field, val) {
  if (!_pwState.slots[slotKey]) return;
  _pwState.slots[slotKey][field] = val;
  if (slotKey === 'sampling' && ['sampler', 'steps', 'knots', 'cfg', 'shift'].includes(field)) _pwState.slots.sampling.preset = 'custom';
  _pwState.activeSceneId = ''; renderPresetWorkshop(); _pwScheduleLiveHudPreview();
}

export function pwAddExtraLora() { _pwState.slots.loras.extra.push({ file: '', strength: 0.8, mode: 'auto' }); renderPresetWorkshop(); }
export function pwUpdateExtraLora(idx, field, val) { const it = _pwState.slots.loras.extra?.[idx]; if (!it) return; it[field] = val; renderPresetWorkshop(); _pwScheduleLiveHudPreview(); }
export function pwRemoveExtraLora(idx) { _pwState.slots.loras.extra?.splice?.(idx, 1); renderPresetWorkshop(); _pwScheduleLiveHudPreview(); }
export function pwToggleBonusDock() { _pwState.bonusOpen = !_pwState.bonusOpen; renderPresetWorkshop(); }

export function pwToggleAllowVariants(enabled) {
  const s = _pwState.slots;
  const fam = _pwVariantFamilyFor(s.sampling.preset);
  s.sampling.allow_variants = enabled ? (fam.length > 1 ? fam : ['pika6', 'lightx2v8']) : [];
  _pwState.activeSceneId = '';
  renderPresetWorkshop();
}

export function pwToggleBonus(kind) {
  const s = _pwState.slots;
  if (kind === 'controlnet') s.bonus.controlnet = s.bonus.controlnet && s.bonus.controlnet !== 'off' ? 'off' : 'auto';
  else if (kind === 'refmod') s.bonus.refmod = !s.bonus.refmod;
  else if (kind === 'inpaint') { s.bonus.inpaint = !s.bonus.inpaint; if (s.bonus.inpaint) s.base.submode = 'inpaint'; else if (s.base.submode === 'inpaint') s.base.submode = 'standard'; }
  renderPresetWorkshop(); _pwScheduleLiveHudPreview();
}

export function pwOnPartDragStart(ev, slotKey, value) { try { ev.dataTransfer.setData('text/plain', JSON.stringify({ slotKey, value })); ev.dataTransfer.effectAllowed = 'copy'; } catch {} }
export function pwOnSlotDragOver(ev, slotKey) { ev.preventDefault(); if (ev.currentTarget?.dataset?.slot === slotKey) ev.currentTarget.classList.add('is-dragover'); }
export function pwOnSlotDragLeave(ev) { ev.currentTarget?.classList?.remove('is-dragover'); }
export function pwOnSlotDrop(ev, slotKey) {
  ev.preventDefault(); ev.currentTarget?.classList?.remove('is-dragover');
  try {
    const data = JSON.parse(ev.dataTransfer?.getData('text/plain') || '');
    if (data?.slotKey === slotKey && data.value != null) pwMountPart(slotKey, data.value);
    else if (data?.slotKey) toast('请将模块拖入对应颜色的插槽');
  } catch {}
}

export function pwApplyPreviewFix(idx) {
  const patch = _pwState.previewPlan?.conflicts?.[idx]?.fix_patch;
  if (!patch) return;
  const s = _pwState.slots;
  if (patch.window_mode != null) s.sampling.window_mode = patch.window_mode;
  if (patch.lora != null) s.loras.primary = patch.lora;
  if (patch.sampler != null) s.sampling.sampler = patch.sampler;
  if (patch.steps != null) s.sampling.steps = Number(patch.steps);
  if (patch.cfg != null) s.sampling.cfg = Number(patch.cfg);
  if (patch.mp != null) s.base.mp = String(patch.mp);
  if (patch.dit_quant != null) s.base.dit_quant = patch.dit_quant;
  if (patch.attn_quant != null) s.base.attn_quant = patch.attn_quant;
  if (patch.vae_dec_quant != null) s.base.vae_dec_quant = patch.vae_dec_quant;
  if (patch.spark_mode != null) s.sampling.spark_mode = patch.spark_mode;
  if (patch.spark_reblock_reuse != null) s.sampling.spark_reblock_reuse = patch.spark_reblock_reuse;
  if (patch.ref_cache != null) s.sampling.ref_cache = patch.ref_cache;
  if (patch.refiner_residency != null) s.hardware.refiner_residency = patch.refiner_residency;
  if (patch.metadata_mode != null) s.hardware.metadata_mode = patch.metadata_mode;
  if ('spark_warmup' in patch) s.sampling.spark_warmup = (patch.spark_warmup === '' || patch.spark_warmup == null) ? null : Number(patch.spark_warmup);
  if (patch.pins != null) s.base.pins = String(patch.pins);
  renderPresetWorkshop(); _pwScheduleLiveHudPreview(true);
  toast('已自动修复参数冲突');
}

export function pwOpenProCaptureModal(taskKind) {
  _pwEnsureGlobalModals();
  const prevMode = store.mode;
  store.mode = 'pro';
  _pwHydrateFromWorkspace(taskKind || store.task);
  store.mode = prevMode;
  _pwState.pendingOrigin = 'pro_capture';
  pwOpenSaveModal('', '💾 打包当前专业模式全套参数为通用配置卡');
}

export function pwOpenSaveModal(editId = '', customTitle = '') {
  _pwEnsureGlobalModals();
  _pwState.saveEditId = editId || '';
  if (!customTitle) _pwState.pendingOrigin = editId ? (_pwGetRecipes().find(r => r.id === editId)?.origin || 'workshop') : 'workshop';
  const titleEl = document.getElementById('pwSaveModalTitle');
  if (titleEl) titleEl.textContent = customTitle || '💾 保存到配置中心（通用协议 v2）';
  const ex = editId ? _pwGetRecipes().find(r => r.id === editId) : null;
  const setV = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
  const catSel = document.getElementById('pwSaveCat');
  const curTask = ex?.target_task || _pwState.slots.base.target_task || 'video';
  if (catSel) catSel.innerHTML = (_PW_CAT_GROUPS[curTask] || _PW_CAT_GROUPS.video).map(g => `<option value="${esc(g.id)}">${esc(g.label)}</option>`).join('');
  if (ex) {
    setV('pwSaveName', ex.name || ''); setV('pwSaveDesc', ex.desc || '');
    setV('pwSaveTags', Array.isArray(ex.scene_tags) ? ex.scene_tags.join(', ') : '');
    setV('pwSaveAuthor', ex.author || '');
    setV('pwSaveCat', _pwInferCategory(ex));
  } else {
    const scene = _pwAllBuiltinTemplates().find(c => c.id === _pwState.activeSceneId);
    const prefix = _pwState.pendingOrigin === 'pro_capture' ? '专业全套配置' : (scene ? `${scene.title} · 我的定制` : '我的配置方案');
    setV('pwSaveName', _pwState.editorTitle || `${prefix} #${_pwGetRecipes().filter(r => !r.builtin).length + 1}`);
    setV('pwSaveDesc', `${_pwSlotSummary('base').main} · ${_pwSlotSummary('sampling').main}`);
    setV('pwSaveTags', _pwState.pendingOrigin === 'pro_capture' ? '专业打包' : (_pwState.slots.hardware.vram_policy === 'low_vram' ? '小显存防爆' : '配置中心'));
    setV('pwSaveAuthor', '');
    setV('pwSaveCat', _pwInferCategory({ target_task: curTask, slots: _pwState.slots }));
  }
  document.getElementById('pwSaveModal')?.classList?.remove('hidden');
}

export function pwCloseSaveModal() { document.getElementById('pwSaveModal')?.classList?.add('hidden'); }

export async function pwConfirmSavePreset() {
  const name = (document.getElementById('pwSaveName')?.value || '').trim();
  if (!name) return toast('请先填写配置名称');
  const desc = (document.getElementById('pwSaveDesc')?.value || '').trim();
  const tagsRaw = (document.getElementById('pwSaveTags')?.value || '').trim();
  const author = (document.getElementById('pwSaveAuthor')?.value || '').trim();
  const category = (document.getElementById('pwSaveCat')?.value || '').trim();
  const scene_tags = tagsRaw ? tagsRaw.split(/[,，\s]+/).map(x => x.trim()).filter(Boolean).slice(0, 8) : [];
  const compiled = _pwCompileToV2Payload();
  const origin = _pwState.pendingOrigin || 'workshop';
  try {
    const res = await callApiJson('/api/recipes', {
      method: 'POST',
      body: JSON.stringify({
        id: _pwState.saveEditId || '', name, desc, author, origin, category,
        badge: origin === 'pro_capture' ? '专业打包' : '配置中心',
        source: origin, schema_version: 2, target_task: compiled.target_task,
        recommended_vram_gb: compiled.recommended_vram_gb, scene_tags,
        required_models: compiled.required_models, slots: compiled.slots, params: compiled.params,
      }),
    });
    store.recipes = res.recipes || []; globalThis.recipes = store.recipes;
    _pwState.activeSavedId = res.recipe?.id || ''; _pwState.activeSceneId = '';
    if (_pwState.view === 'editor') { _pwState.editorMode = 'edit_saved'; _pwState.editorTitle = res.recipe?.name || name; }
    if (res.recipe) _pwSyncActivePresetsAfterSave(res.recipe);
    pwCloseSaveModal(); renderRecipePills(); invokeAction('renderBeginnerPresetDocks'); pwSyncProPresetBars();
    if (_pwState.open) renderPresetWorkshop();
    toast(`已保存并同步：${_pwGetI18n()?.protect?.(name) || name}`);
  } catch (err) { toast('保存失败：' + (err?.message || err)); }
}

export function pwToggleDefaultRecipe(id) {
  const cur = _pwGetStorage(_PW_DEFAULT_RECIPE_KEY) || '';
  _pwSetStorage(_PW_DEFAULT_RECIPE_KEY, cur === id ? '' : id);
  toast(cur === id ? '已取消启动默认配置' : '已设为启动默认配置（下次打开自动套用）');
  renderPresetWorkshop();
}

export async function pwDeleteSavedRecipe(id) {
  try {
    const res = await callApiJson('/api/recipes/' + encodeURIComponent(id), { method: 'DELETE' });
    store.recipes = res.recipes || []; globalThis.recipes = store.recipes;
    if (_pwState.activeSavedId === id) _pwState.activeSavedId = '';
    if (_pwGetStorage(_PW_DEFAULT_RECIPE_KEY) === id) _pwSetStorage(_PW_DEFAULT_RECIPE_KEY, '');
    ['video', 'swap', 'image'].forEach(k => { if (state[k]?.activePreset?.id === id) { state[k].activePreset = null; invokeAction('bwOnPresetDeleted', k); } });
    renderRecipePills(); invokeAction('renderBeginnerPresetDocks'); pwSyncProPresetBars();
    if (_pwState.open) renderPresetWorkshop();
    toast('已删除该自定义配置');
  } catch (err) { toast(err?.message || '删除失败'); }
}

function _pwDownloadJsonFile(filename, dataObj) {
  if (typeof Blob !== 'function' || typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') return toast('当前环境不支持文件下载');
  const url = URL.createObjectURL(new Blob([JSON.stringify(dataObj, null, 2)], { type: 'application/json;charset=utf-8' }));
  const a = document.createElement('a'); a.href = url; a.download = filename;
  document.body?.appendChild?.(a); a.click?.(); a.remove?.();
  setTimeout(() => URL.revokeObjectURL?.(url), 1000);
}

export function pwExportCurrentJson() {
  const compiled = _pwCompileToV2Payload();
  const scene = _pwAllBuiltinTemplates().find(c => c.id === _pwState.activeSceneId);
  const saved = _pwGetRecipes().find(r => r.id === _pwState.activeSavedId);
  const name = _pwState.editorTitle || saved?.name || scene?.title || 'Tela_Workshop_Preset';
  const author = (document.getElementById('pwSaveAuthor')?.value || saved?.author || '').trim();
  const safeName = String(name).replace(/[\\/:*?"<>|\s]+/g, '_').slice(0, 48) || 'tela_preset';
  _pwDownloadJsonFile(`${safeName}.tela-preset.json`, { id: saved?.id || `preset_${Date.now()}`, name, author, origin: saved?.origin || 'workshop', builtin: false, badge: 'Tela 分享卡 v2', source: 'tela_preset_v2', desc: saved?.desc || scene?.desc || '由 Tela Studio 配置中心导出的全链路配置分享卡', saved_at: new Date().toISOString().slice(0, 16).replace('T', ' '), schema_version: 2, target_task: compiled.target_task, recommended_vram_gb: compiled.recommended_vram_gb, required_models: compiled.required_models, scene_tags: saved?.scene_tags || ['Tela配置中心', compiled.target_task], slots: compiled.slots, params: compiled.params });
  toast(`已导出分享卡：${safeName}.tela-preset.json`);
}

export function pwExportRecipeById(id) {
  const rec = _pwGetRecipes().find(r => r.id === id);
  if (rec) {
    const safeName = String(rec.name || id).replace(/[\\/:*?"<>|\s]+/g, '_').slice(0, 48);
    _pwDownloadJsonFile(`${safeName}.tela-preset.json`, { schema_version: 2, ...rec });
    toast(`已导出：${safeName}.tela-preset.json`);
    return;
  }
  const tpl = _pwAllBuiltinTemplates().find(c => c.id === id);
  if (!tpl) return;
  const compiled = _pwCompileToV2Payload(_pwResolveCardSlots(tpl));
  const safeName = String(tpl.title || id).replace(/[\\/:*?"<>|\s]+/g, '_').slice(0, 48);
  _pwDownloadJsonFile(`${safeName}.tela-preset.json`, { id: tpl.id, name: tpl.title, author: 'Tela 官方', origin: 'builtin', builtin: false, badge: 'Tela 分享卡 v2', source: 'tela_preset_v2', desc: tpl.desc || '', schema_version: 2, target_task: compiled.target_task, recommended_vram_gb: compiled.recommended_vram_gb, required_models: compiled.required_models, scene_tags: tpl.chips || [compiled.target_task], slots: compiled.slots, params: compiled.params });
  toast(`已导出：${safeName}.tela-preset.json`);
}

export function pwExportMyBundle() {
  const saved = _pwGetRecipes().filter(r => !r.builtin);
  if (!saved.length) return toast('当前暂无自建配置，请点击任意卡片上的「📤 导出」导出单份配置');
  if (saved.length === 1) return pwExportRecipeById(saved[0].id);
  const stamp = new Date().toISOString().slice(0, 10);
  _pwDownloadJsonFile(`tela_my_presets_${stamp}.tela-presets-bundle.json`, { schema_version: 2, bundle: true, exported_at: new Date().toISOString().slice(0, 16).replace('T', ' '), count: saved.length, recipes: saved.map(r => ({ schema_version: 2, ...r })) });
  toast(`已打包导出全部 ${saved.length} 套我的配置`);
}

/* --- Universal Importer (Tela Preset v2 + ComfyUI JSON) --- */

export function pwOpenUniversalImporter(preferredTask = '') {
  _pwEnsureGlobalModals();
  _pwState.importTargetTask = ['video', 'swap', 'image'].includes(preferredTask) ? preferredTask : (store.task || 'video');
  _pwState.importDraft = null;
  const ta = document.getElementById('pwImportJsonText'); if (ta) ta.value = '';
  const pv = document.getElementById('pwImportPreviewBox'); if (pv) pv.innerHTML = '';
  const btn = document.getElementById('pwBtnCommitImport'); if (btn) btn.disabled = true;
  document.getElementById('pwImportModal')?.classList?.remove('hidden');
}

export function pwCloseImportModal() { document.getElementById('pwImportModal')?.classList?.add('hidden'); }
export function pwTriggerImportPick() { _pwEnsureGlobalModals(); document.getElementById('pwImportFileInput')?.click?.(); }
export function pwOnModalImportDragOver(ev) { ev.preventDefault(); document.getElementById('pwModalImportDrop')?.classList?.add('is-dragover'); }
export function pwOnModalImportDragLeave() { document.getElementById('pwModalImportDrop')?.classList?.remove('is-dragover'); }
export function pwOnModalImportDrop(ev) { ev.preventDefault(); document.getElementById('pwModalImportDrop')?.classList?.remove('is-dragover'); const f = ev.dataTransfer?.files?.[0]; if (f) _pwReadAndImportFile(f, { previewInModal: true }); }
export function pwHandleImportFile(ev) { const f = ev.target?.files?.[0]; if (f) _pwReadAndImportFile(f, { previewInModal: !document.getElementById('pwImportModal')?.classList?.contains('hidden') }); if (ev.target) ev.target.value = ''; }

async function _pwParseRawImportText(raw, fallbackName = '导入配置') {
  const parsed = JSON.parse(raw);
  if (parsed && typeof parsed === 'object' && parsed.bundle && Array.isArray(parsed.recipes) && parsed.recipes.length) {
    const items = parsed.recipes.filter(x => x && typeof x === 'object' && (x.params || x.slots));
    if (!items.length) throw new Error('配置合集内无有效配置项');
    const bodies = items.map((it, idx) => { _pwHydrateFromRecipe(it); const c = _pwCompileToV2Payload(); return { name: String(it.name || `${fallbackName} #${idx + 1}`).trim(), desc: String(it.desc || '导入的配置合集'), author: String(it.author || '').trim(), origin: it.origin || 'imported', badge: '导入合集', source: 'tela_preset_v2', schema_version: 2, target_task: c.target_task, recommended_vram_gb: it.recommended_vram_gb || c.recommended_vram_gb, required_models: Array.isArray(it.required_models) ? it.required_models : c.required_models, scene_tags: Array.isArray(it.scene_tags) ? it.scene_tags : ['导入配置'], slots: c.slots, params: c.params }; });
    return { kindLabel: `Tela 配置合集 (${bodies.length} 套)`, highlights: bodies.slice(0, 6).map(b => `${b.name} (${b.target_task.toUpperCase()})`), saveBody: bodies[0], bundleBodies: bodies };
  }
  if (parsed && typeof parsed === 'object' && (parsed.schema_version || (parsed.params && parsed.name))) {
    _pwHydrateFromRecipe(parsed);
    const compiled = _pwCompileToV2Payload(), pi = pwPluginInfo(compiled.slots);
    return {
      kindLabel: 'Tela 通用配置卡 v2',
      highlights: [`任务：${compiled.target_task.toUpperCase()}`, `底模与模式：${_pwSlotSummary('base').main}`, `采样流派：${_pwSlotSummary('sampling').main}`, ...(pi.latentActive || pi.pixelActive ? [`画质放大：${_pwSlotSummary('upscale').main}`] : [])],
      saveBody: { name: String(parsed.name || fallbackName).trim(), desc: String(parsed.desc || '导入的配置分享卡'), author: String(parsed.author || '').trim(), origin: parsed.origin || 'imported', badge: '导入分享卡', source: 'tela_preset_v2', schema_version: 2, target_task: compiled.target_task, recommended_vram_gb: parsed.recommended_vram_gb || compiled.recommended_vram_gb, required_models: Array.isArray(parsed.required_models) ? parsed.required_models : compiled.required_models, scene_tags: Array.isArray(parsed.scene_tags) ? parsed.scene_tags : ['导入配置'], slots: compiled.slots, params: compiled.params },
    };
  }
  const comfy = await callApiJson('/api/recipes/parse-comfy', { method: 'POST', body: JSON.stringify({ raw_json: raw }) });
  _pwHydrateFromRecipe({ name: comfy.suggested_name || fallbackName, target_task: 'video', params: comfy.params || {} });
  const compiled = _pwCompileToV2Payload();
  const reqModels = [...new Set([...(compiled.required_models || []), ...(comfy.params?.referenced_models || [])])];
  return {
    kindLabel: 'ComfyUI 工作流自动提取',
    highlights: (comfy.highlights || []).map(h => `${h.key}：${h.value}`),
    saveBody: { name: comfy.suggested_name || fallbackName, desc: '从 ComfyUI 工作流自动提取 Sigmas / Spark / LoRA 与画质参数', author: '', origin: 'comfyui', badge: 'ComfyUI 提取', source: 'comfyui', schema_version: 2, target_task: compiled.target_task, recommended_vram_gb: compiled.recommended_vram_gb, required_models: reqModels, scene_tags: ['ComfyUI提取', 'Sigmas曲线'], slots: compiled.slots, params: compiled.params },
  };
}

export async function pwParseImportTextarea() {
  const raw = (document.getElementById('pwImportJsonText')?.value || '').trim();
  if (!raw) return toast('请先粘贴 JSON 文本或拖入文件');
  try {
    const draft = await _pwParseRawImportText(raw, '粘贴导入配置');
    _pwState.importDraft = draft;
    const pv = document.getElementById('pwImportPreviewBox');
    if (pv) pv.innerHTML = `<div class="pw-imp-preview"><strong>✓ 已识别为：${esc(draft.kindLabel)} —「${esc(draft.saveBody.name)}」</strong>${draft.highlights.slice(0, 6).map(h => `<div>• ${esc(h)}</div>`).join('')}</div>`;
    const btn = document.getElementById('pwBtnCommitImport'); if (btn) btn.disabled = false;
  } catch (err) { toast('解析失败：' + (err?.message || '请检查是否为有效的 JSON')); }
}

export async function pwCommitUniversalImport() {
  if (!_pwState.importDraft?.saveBody) return;
  try {
    if (Array.isArray(_pwState.importDraft.bundleBodies) && _pwState.importDraft.bundleBodies.length > 1) {
      let lastRes = null;
      for (const body of _pwState.importDraft.bundleBodies) lastRes = await callApiJson('/api/recipes', { method: 'POST', body: JSON.stringify(body) });
      store.recipes = lastRes?.recipes || store.recipes; globalThis.recipes = store.recipes;
      pwCloseImportModal(); renderRecipePills(); invokeAction('renderBeginnerPresetDocks'); pwSyncProPresetBars();
      if (_pwState.open) renderPresetWorkshop();
      return toast(`已批量导入 ${_pwState.importDraft.bundleBodies.length} 套配置到「我的配置」`);
    }
    const res = await callApiJson('/api/recipes', { method: 'POST', body: JSON.stringify(_pwState.importDraft.saveBody) });
    store.recipes = res.recipes || []; globalThis.recipes = store.recipes;
    const rec = res.recipe; _pwState.activeSavedId = rec?.id || '';
    pwCloseImportModal(); renderRecipePills();
    if (_pwState.open) {
      if (_pwState.view === 'list') renderPresetWorkshop();
      else { _pwState.editorMode = 'edit_saved'; _pwState.editorTitle = rec?.name || ''; renderPresetWorkshop(); _pwScheduleLiveHudPreview(true); }
      toast(`已一键导入配置卡：${rec?.name || ''}`);
    } else if (store.mode === 'beginner') { invokeAction('pwApplyPresetToBeginner', rec?.target_task || 'video', rec.id); toast(`已一键导入并套用配置卡：${rec?.name || ''}`); }
    else { _pwHydrateFromRecipe(rec); pwApplyAndGo(); toast(`已一键导入并套用配置卡：${rec?.name || ''}`); }
  } catch (err) { toast('保存导入配置失败：' + (err?.message || err)); }
}

function _pwReadAndImportFile(file, opts = {}) {
  if (typeof FileReader !== 'function') return;
  const reader = new FileReader();
  reader.onload = async () => {
    const raw = String(reader.result || '').trim();
    if (!raw) return toast('文件内容为空');
    const cleanName = file.name.replace(/\.tela-preset\.json$|\.json$/i, '');
    if (opts.previewInModal) {
      const ta = document.getElementById('pwImportJsonText'); if (ta) ta.value = raw;
      await pwParseImportTextarea();
      return;
    }
    try {
      const draft = await _pwParseRawImportText(raw, cleanName);
      _pwState.importDraft = draft;
      await pwCommitUniversalImport();
    } catch (err) { toast('导入失败：' + (err?.message || '请检查是否为有效的 JSON 文件')); }
  };
  reader.readAsText(file, 'utf-8');
}

/* ================= APPLY TO WORKSPACE & EIGA HANDOFF ================= */

function _pwSetDomVal(id, val) { const el = document.getElementById(id); if (el && val != null) el.value = String(val); }

async function _pwSyncSettingsIfChanged(s) {
  const curCfg = _pwGetStatus()?.config || {};
  const settingsPatch = {};
  if (s.hardware.vram_policy && s.hardware.vram_policy !== curCfg.vram_policy) settingsPatch.vram_policy = s.hardware.vram_policy;
  if (s.hardware.video_codec && s.hardware.video_codec !== curCfg.video_codec) settingsPatch.video_codec = s.hardware.video_codec;
  if (Object.keys(settingsPatch).length) {
    try {
      const updated = await callApiJson('/api/settings', { method: 'POST', body: JSON.stringify(settingsPatch) });
      if (store.appStatus && updated?.config) store.appStatus.config = updated.config;
    } catch {}
  }
}

export async function pwApplyAndGo() {
  _pwEnforceFoolproofing();
  const compiled = _pwCompileToV2Payload();
  const s = _pwState.slots;
  const targetTask = compiled.target_task;
  const keepBeginner = _pwState.returnMode === 'beginner';

  await _pwSyncSettingsIfChanged(s);

  const activeScene = _pwAllBuiltinTemplates().find(c => c.id === _pwState.activeSceneId);
  const activeSaved = _pwGetRecipes().find(r => r.id === _pwState.activeSavedId);
  const pi = pwPluginInfo(s);
  if (state[targetTask]) {
    state[targetTask].activePreset = {
      id: activeSaved?.id || activeScene?.id || `workshop_${Date.now()}`,
      name: _pwState.editorTitle || activeSaved?.name || activeScene?.title || '定制配置',
      icon: activeScene?.icon || '⚡',
      desc: activeSaved?.desc || activeScene?.desc || `${_pwSlotSummary('base').main} · ${_pwSlotSummary('sampling').main}`,
      origin: activeSaved?.origin || (activeScene ? 'builtin' : 'workshop'),
      author: activeSaved?.author || '',
      ...compiled,
    };
    state[targetTask].begPlugins = { latent: pi.latentActive, pixel: pi.pixelActive };
    if (keepBeginner) invokeAction('bwOnWorkshopApplied', targetTask);
  }

  closePresetWorkshop({ skipRestoreView: true });
  setMode(keepBeginner ? 'beginner' : 'pro', false);
  setTask(targetTask);

  if (targetTask === 'video') {
    if (['standard', 'multiref', 'fl2va', 'inpaint', 'extend'].includes(s.base.submode)) setVidSubmode(s.base.submode);
    if (!keepBeginner) {
      const matchedBuiltin = activeScene?.recipeId;
      if (matchedBuiltin && _pwGetRecipes().some(r => r.id === matchedBuiltin)) applyRecipe(matchedBuiltin, { preserveCanvas: false });
    }
    _pwSetDomVal('pvCkpt', s.base.checkpoint || 'auto'); _pwSetDomVal('pvDitQuant', s.base.dit_quant || 'auto');
    _pwSetDomVal('pvAttnQuant', s.base.attn_quant || 'auto'); _pwSetDomVal('pvVaeDec', s.base.vae_dec_quant || 'int8');
    syncVidField('aspect', s.base.aspect || '16:9'); syncVidField('mp', s.base.mp || '0.98');
    const secStr = String(s.base.seconds || 5);
    if (['2.5', '3', '5', '10', '15', '20', '30', '45', '60', '90', '120'].includes(secStr)) onVidDurPreset(keepBeginner ? 'b' : 'p', secStr);
    else syncVidField('seconds', Number(s.base.seconds || 5));
    _pwSetDomVal('pvDwd', s.sampling.dwd_adapter || ''); refreshCompatibilitySelects();
    const loras = _pwGetStatus()?.models?.available_loras || [];
    const wantRef = pi.isRefLocked || s.base.prefer_role === 'ref2va';
    const pickL = pred => (wantRef ? loras.find(l => l.role === 'ref2va' && pred(String(l.filename || '').toLowerCase())) : null)?.filename || loras.find(l => pred(String(l.filename || '').toLowerCase()))?.filename || '';
    const rMap = { auto_lightx2v: () => (wantRef ? pickL(f => f.includes('ref2v_turbo_8step')) : '') || pickL(f => f.includes('fl2v_turbo_8step')), auto_lightx2v_4step: () => pickL(f => f.includes('4step') && (f.includes('lightx2v') || f.includes('turbo'))) || pickL(f => f.includes('fl2v_turbo_8step')), auto_anyflow2: () => pickL(f => f.includes('anyflow')), auto_pika_8step: () => pickL(f => f.includes('pika') && f.includes('8step')) || pickL(f => f.includes('pika')), auto_pika: () => pickL(f => f.includes('pika') && !f.includes('8step')) || pickL(f => f.includes('pika')) };
    const chosenLora = rMap[s.loras.primary] ? (rMap[s.loras.primary]() || 'none') : (s.loras.primary || 'none');
    syncVidField('lora', chosenLora, { skipAlign: true }); syncVidField('loraStr', Number(s.loras.primary_strength ?? 1.0));
    _pwSetDomVal('pvLora2', s.loras.secondary || ''); _pwSetDomVal('pvLora2Str', Number(s.loras.secondary_strength ?? 0.8));
    state.video.extraLoras = (s.loras.extra || []).filter(x => x && x.file).map(x => ({ ...x })); renderExtraLoras('video');
    [['pvSampler', s.sampling.sampler || 'auto'], ['pvSteps', Number(s.sampling.steps ?? 0)], ['pvCfg', Number(s.sampling.cfg ?? 1.0)], ['pvShift', s.sampling.shift || ''], ['pvKnots', s.sampling.knots || ''], ['pvSpark', s.sampling.spark_mode || 'on'], ['pvTau', s.sampling.spark_tau ?? ''], ['pvWarm', s.sampling.spark_warmup ?? ''], ['pvMinRows', s.sampling.spark_min_rows ?? ''], ['pvRefCache', s.sampling.ref_cache || 'off'], ['pvStepCache', s.sampling.step_cache || 'off'], ['pvSpectral', s.sampling.spectral || 'off'], ['pvWinMode', s.sampling.window_mode || 'auto'], ['pvRefinerRes', s.hardware.refiner_residency || 'auto'], ['pvMetaMode', s.hardware.metadata_mode || 'embed']].forEach(([id, v]) => _pwSetDomVal(id, v));
    state.video.spectral = s.sampling.spectral || 'off'; syncSparkReblockReuse('video', s.sampling.spark_reblock_reuse || 'on');
    syncLatentUpscale('video', 'latentUpscaler', pi.latentActive ? pi.latentModel : 'off'); syncLatentUpscale('video', 'mode', s.upscale.latent_mode || 'split'); syncLatentUpscale('video', 'scale', Number(s.upscale.latent_scale || 2.0)); syncLatentUpscale('video', 'denoise', Number(s.upscale.latent_denoise ?? 0.45));
    syncChainedUpscale('video', 'upscaler', pi.pixelActive ? pi.pixelModel : 'off'); syncChainedUpscale('video', 'scale', Number(s.upscale.pixel_scale || 2.0)); syncChainedUpscale('video', 'detail', Number(s.upscale.pixel_detail ?? 1.0)); syncChainedUpscale('video', 'colorFix', s.upscale.pixel_color_fix || 'lab'); syncChainedUpscale('video', 'tile', Number(s.upscale.pixel_tile || 0));
    syncVidField('audio', s.hardware.audio_mode || 'generate'); syncControlField('video', 'controlnet', s.bonus.controlnet || 'off');
    drawSig(); syncBeginnerRecipeSelect(); updateBeginnerSyncBanner();
  } else if (targetTask === 'image') {
    setImgSubmode(s.base.submode === 'inpaint' ? 'inpaint' : 'standard');
    [['piCkpt', s.base.checkpoint || 'auto'], ['piDitQuant', s.base.dit_quant || 'auto'], ['piAttnQuant', s.base.attn_quant || 'auto'], ['piSteps', Number(s.sampling.steps || 6)], ['piCfg', Number(s.sampling.cfg ?? 1.0)], ['piSampler', s.sampling.sampler || 'auto'], ['piRefinerRes', s.hardware.refiner_residency || 'auto'], ['piMetaMode', s.hardware.metadata_mode || 'embed']].forEach(([id, v]) => _pwSetDomVal(id, v));
    syncImgField('aspect', s.base.aspect || '9:16'); syncImgField('mp', s.base.mp || '4mp'); syncImgField('lora', s.loras.primary || 'none'); syncImgField('loraStr', Number(s.loras.primary_strength ?? 0.8));
    syncChainedUpscale('image', 'upscaler', pi.pixelActive ? pi.pixelModel : 'off'); syncChainedUpscale('image', 'scale', Number(s.upscale.pixel_scale || 2.0)); syncChainedUpscale('image', 'detail', Number(s.upscale.pixel_detail ?? 1.0)); syncChainedUpscale('image', 'colorFix', s.upscale.pixel_color_fix || 'lab'); syncChainedUpscale('image', 'tile', Number(s.upscale.pixel_tile || 0));
  } else {
    state.swap.roleInputMode = s.base.role_input_mode || 'character';
    setSwapEngine(s.base.submode || 'ref2va', { preserveCkpt: false, preserveMp: true, silent: true });
    [['psCkpt', s.base.checkpoint || 'auto'], ['psDitQuant', s.base.dit_quant || 'auto'], ['psAttnQuant', s.base.attn_quant || 'auto'], ['psVaeDec', s.base.vae_dec_quant || 'int8'], ['psSpark', s.sampling.spark_mode || 'on'], ['psRefCache', s.sampling.ref_cache || 'off'], ['psStepCache', s.sampling.step_cache || 'off'], ['psSpectral', s.sampling.spectral || 'off'], ['psRefinerRes', s.hardware.refiner_residency || 'auto'], ['psMetaMode', s.hardware.metadata_mode || 'embed']].forEach(([id, v]) => _pwSetDomVal(id, v));
    syncSparkReblockReuse('swap', s.sampling.spark_reblock_reuse || 'on');
    syncSwapField('aspect', s.base.aspect || 'auto'); syncSwapField('mp', s.base.mp || '0.98'); syncSwapField('lora', s.loras.primary || 'none'); syncSwapField('loraStr', Number(s.loras.primary_strength ?? 1.0));
    syncSwapField('pins', s.base.pins || ''); syncSwapField('keyframeUntil', s.base.keyframe_until ?? 0.9);
    syncLatentUpscale('swap', 'latentUpscaler', pi.latentActive ? pi.latentModel : 'off'); syncChainedUpscale('swap', 'upscaler', pi.pixelActive ? pi.pixelModel : 'off'); syncChainedUpscale('swap', 'tile', Number(s.upscale.pixel_tile || 0)); syncControlField('swap', 'controlnet', s.bonus.controlnet || 'off');
    invokeAction('renderSwapDrops'); invokeAction('bwRenderSwapGuideBanners');
  }
  invokeAction('renderBeginnerPresetDocks'); pwSyncProPresetBars();
  schedulePreview(true);
  toast(`⚡ 已套用配置到「${targetTask === 'image' ? '超清生图' : (targetTask === 'swap' ? '视频换人' : '视频生成')}」`);
}

function _pwApplyLiveTaskSlots(targetTask, s) {
  if (targetTask === 'video') {
    if (['standard', 'multiref', 'fl2va', 'inpaint', 'extend'].includes(s.base.submode)) setVidSubmode(s.base.submode);
    syncVidField('aspect', s.base.aspect || '16:9'); syncVidField('mp', s.base.mp || '0.98'); syncVidField('audio', s.hardware.audio_mode || 'generate');
  } else if (targetTask === 'swap') {
    state.swap.roleInputMode = s.base.role_input_mode || 'character';
    setSwapEngine(s.base.submode || 'ref2va', { preserveCkpt: true, preserveMp: true, silent: true });
    syncSwapField('pins', s.base.pins || ''); syncSwapField('keyframeUntil', s.base.keyframe_until ?? 0.9);
    invokeAction('renderSwapDrops'); invokeAction('bwRenderSwapGuideBanners');
  } else if (targetTask === 'image') {
    setImgSubmode(s.base.submode === 'inpaint' ? 'inpaint' : 'standard');
    syncImgField('aspect', s.base.aspect || '9:16'); syncImgField('mp', s.base.mp || '4mp');
  }
  _pwSyncSettingsIfChanged(s);
}

function _pwSyncActivePresetsAfterSave(rec) {
  const t = rec?.target_task || 'video';
  if (state[t]?.activePreset?.id === rec.id) {
    state[t].activePreset = rec;
    _pwApplyLiveTaskSlots(t, _pwSlotsFromRecipe(rec));
    schedulePreview(true);
  }
}

export function pwSyncProPresetBars() {
  ['swap', 'image'].forEach(tk => {
    const el = document.getElementById(`proPresetBar-${tk}`);
    if (!el) return;
    const builtins = pwGetSceneCards(tk);
    const customs = _pwGetRecipes().filter(r => !r.builtin && (r.target_task || 'video') === tk);
    const curId = state[tk]?.activePreset?.id || '';
    const optHtml = `<option value="">从配置中心快速切换...</option>` +
      (customs.length ? `<optgroup label="我保存的配置">${customs.map(r => `<option value="saved:${esc(r.id)}"${curId === r.id ? ' selected' : ''} data-i18n-skip>${esc(r.name)}</option>`).join('')}</optgroup>` : '') +
      `<optgroup label="官方预设">${builtins.map(c => `<option value="builtin:${esc(c.id)}"${curId === c.id ? ' selected' : ''}>${esc(c.title)}</option>`).join('')}</optgroup>`;
    el.innerHTML = `<span class="pw-pro-bar-lbl">配置中心</span><select class="pw-pro-bar-sel" onchange="if(this.value)pwApplyPresetToPro('${tk}',this.value)">${optHtml}</select><button type="button" class="btn btn-sm" onclick="openPresetWorkshop('${tk}')">管理全部</button>`;
  });
}

export function pwApplyPresetToPro(tk, val) {
  const [kind, id] = String(val || '').split(':');
  const src = kind === 'saved' ? _pwGetRecipes().find(r => r.id === id) : _pwAllBuiltinTemplates().find(c => c.id === id);
  if (!src) return;
  _pwState.returnMode = 'pro'; _pwHydrateFromRecipe(src);
  _pwState.activeSavedId = kind === 'saved' ? src.id : ''; _pwState.activeSceneId = kind === 'builtin' ? src.id : '';
  _pwState.editorTitle = src.name || src.title || '';
  return pwApplyAndGo();
}

export function initPresetWorkshop() { _pwEnsureGlobalModals(); pwSyncProPresetBars(); }

registerActions({
  openPresetWorkshop, closePresetWorkshop, togglePresetWorkshop, renderPresetWorkshop, initPresetWorkshop, pwSelectSlot, pwSetListFilter, pwSetListSubFilter, pwToggleAdvFold, pwStartNewPreset, pwPickNewTask, pwBackToList, pwSyncProPresetBars, pwApplyPresetToPro,
  pwEditPresetFromList, pwDuplicatePreset, pwUsePresetFromList, pwPickCardVariant, pwToggleCardPlugin, pwSetEditorTitle, pwQuickSaveFromEditor, pwAutoTuneForGpu, pwSetTargetTask, pwMountPart, pwEjectSlot, pwUpdateField,
  pwAddExtraLora, pwUpdateExtraLora, pwRemoveExtraLora, pwToggleBonusDock, pwToggleBonus, pwToggleAllowVariants, pwOnPartDragStart, pwOnSlotDragOver, pwOnSlotDragLeave, pwOnSlotDrop, pwApplyPreviewFix,
  pwOpenProCaptureModal, pwOpenSaveModal, pwCloseSaveModal, pwConfirmSavePreset, pwOpenUniversalImporter, pwCloseImportModal, pwOnModalImportDragOver, pwOnModalImportDragLeave, pwOnModalImportDrop,
  pwParseImportTextarea, pwCommitUniversalImport, pwToggleDefaultRecipe, pwDeleteSavedRecipe, pwExportCurrentJson, pwExportRecipeById, pwExportMyBundle, pwTriggerImportPick, pwHandleImportFile, pwApplyAndGo,
});
