// 二进制 .skel 输出器的验证：用官方 spine-core 4.2 分别按 JSON（SkeletonJson）和二进制（SkeletonBinary）读同一副骨骼，
// 把读出来的骨骼数据逐项比对（骨骼、插槽、约束、皮肤和每个附件、事件、每个动作的每条时间轴的关键帧和曲线采样），
// 浮点数允许 32 位精度的舍入误差。
// 用法：node skelbin_check.js <spine-core-4.2 iife.js> <清单.json：[{json, skel, atlas, name}]>
// 输出每副骨骼一行：「一致」或第一处不一致的位置；全部一致时退出码 0。
const fs = require('fs'), vm = require('vm');
const ctx = { console, Math, Float32Array, Int16Array, Uint16Array, Uint8Array, Int8Array, DataView, ArrayBuffer, TextDecoder,
              Array, Object, Error, Map, Set, JSON, Number, String, parseInt, parseFloat, isNaN };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), ctx);
const S = ctx.spine;
const list = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));

const SKIP = new Set(['edges', 'width', 'height', 'hullLength', 'color0', 'id', 'tempColor', 'tempColor2', 'region',
                      'rendererObject', 'uvs', 'offset', 'name_', 'propertyIds', 'hash', 'version', 'fps', 'imagesPath',
                      'audioPath', 'icon', 'visible']);

function canonAtt(a) {
  if (!a) return null;
  const o = { type: a.constructor.name, name: a.name };
  for (const k of ['path', 'x', 'y', 'scaleX', 'scaleY', 'rotation', 'worldVerticesLength', 'closed', 'constantSpeed'])
    if (a[k] !== undefined) o[k] = a[k];
  // 裁剪、包围盒、路径、点附件的颜色只是编辑器里显示用的（二进制只在 nonessential 里存，原版也不写），游戏不用，不比
  const editorColor = ['ClippingAttachment', 'BoundingBoxAttachment', 'PathAttachment', 'PointAttachment'].some(t => a.constructor.name.endsWith(t));
  if (a.color && !editorColor) o.color = [a.color.r, a.color.g, a.color.b, a.color.a];
  if (a.vertices) o.vertices = Array.from(a.vertices);
  if (a.bones) o.bones = Array.from(a.bones);
  if (a.regionUVs) o.regionUVs = Array.from(a.regionUVs);
  if (a.triangles) o.triangles = Array.from(a.triangles);
  if (a.lengths) o.lengths = Array.from(a.lengths);
  if (a.endSlot !== undefined) o.endSlot = a.endSlot ? a.endSlot.name : null;
  if (a.parentMesh !== undefined) o.parentMesh = a.parentMesh ? a.parentMesh.name : null;
  if (a.timelineAttachment) o.timelineAttachment = a.timelineAttachment.name;
  if (a.sequence) o.sequence = [a.sequence.regions.length, a.sequence.start, a.sequence.digits, a.sequence.setupIndex];
  if (a.region) o.regionName = a.region.name;
  if (a.width !== undefined && a.constructor.name === 'RegionAttachment') { o.w = a.width; o.h = a.height; }
  return o;
}

function canonTimeline(t, sd) {
  const o = { type: t.constructor.name };
  for (const k of ['slotIndex', 'boneIndex', 'constraintIndex']) if (t[k] !== undefined) o[k] = t[k];
  if (t.frames) o.frames = Array.from(t.frames);
  if (t.curves) o.curves = Array.from(t.curves);
  if (t.attachmentNames) o.attachmentNames = Array.from(t.attachmentNames);
  if (t.vertices) o.vertices = t.vertices.map(v => v ? Array.from(v) : null);
  if (t.attachment) o.attachment = t.attachment.name;
  // JSON 里「恢复原始顺序」记成 null，二进制只能存成 0,1,2… 的原始顺序数组：运行时效果一样，比对时当成同一个
  if (t.drawOrders) o.drawOrders = t.drawOrders.map(v => v ? Array.from(v) : sd.slots.map((_s, i) => i));
  if (t.events) o.events = t.events.map(e => [e.time, e.data.name, e.intValue, e.floatValue, e.stringValue, e.volume, e.balance]);
  if (t.inherit) o.inherit = Array.from(t.inherit);
  return o;
}

function canon(sd) {
  const o = {};
  o.bones = sd.bones.map(b => [b.name, b.parent ? b.parent.name : null, b.rotation, b.x, b.y, b.scaleX, b.scaleY, b.shearX,
                                b.shearY, b.length, b.inherit, b.skinRequired]);
  o.slots = sd.slots.map(s => [s.name, s.boneData.name, s.color.r, s.color.g, s.color.b, s.color.a,
                                s.darkColor ? [s.darkColor.r, s.darkColor.g, s.darkColor.b] : null, s.attachmentName, s.blendMode]);
  o.ik = sd.ikConstraints.map(c => [c.name, c.order, c.bones.map(b => b.name), c.target.name, c.mix, c.softness, c.bendDirection,
                                    c.compress, c.stretch, c.uniform, c.skinRequired]);
  o.transform = sd.transformConstraints.map(c => [c.name, c.order, c.bones.map(b => b.name), c.target.name, c.local, c.relative,
    c.offsetRotation, c.offsetX, c.offsetY, c.offsetScaleX, c.offsetScaleY, c.offsetShearY, c.mixRotate, c.mixX, c.mixY,
    c.mixScaleX, c.mixScaleY, c.mixShearY, c.skinRequired]);
  o.path = sd.pathConstraints.map(c => [c.name, c.order, c.bones.map(b => b.name), c.target.name, c.positionMode, c.spacingMode,
    c.rotateMode, c.offsetRotation, c.position, c.spacing, c.mixRotate, c.mixX, c.mixY, c.skinRequired]);
  o.physics = sd.physicsConstraints.map(c => [c.name, c.order, c.bone.name, c.x, c.y, c.rotate, c.scaleX, c.shearX, c.limit,
    c.step, c.inertia, c.strength, c.damping, c.massInverse, c.wind, c.gravity, c.mix, c.skinRequired]);
  o.defaultSkin = sd.defaultSkin ? sd.defaultSkin.name : null;
  o.skins = {};
  for (const sk of sd.skins) {
    const atts = [];
    sk.attachments.forEach((m, slotIndex) => {
      if (!m) return;
      for (const key of Object.keys(m).sort()) atts.push([sd.slots[slotIndex].name, key, canonAtt(m[key])]);
    });
    atts.sort((a, b) => (a[0] + '\u0000' + a[1]).localeCompare(b[0] + '\u0000' + b[1]));
    o.skins[sk.name] = { bones: sk.bones.map(b => b.name), constraints: sk.constraints.map(c => c.name), atts };
  }
  o.events = sd.events.map(e => [e.name, e.intValue, e.floatValue, e.stringValue || '', e.audioPath, e.volume, e.balance]);
  o.animations = {};
  for (const a of sd.animations) {
    const tl = a.timelines.map(t => canonTimeline(t, sd));
    tl.sort((x, y) => JSON.stringify([x.type, x.slotIndex, x.boneIndex, x.constraintIndex, x.attachment])
                     .localeCompare(JSON.stringify([y.type, y.slotIndex, y.boneIndex, y.constraintIndex, y.attachment])));
    o.animations[a.name] = { duration: a.duration, timelines: tl };
  }
  return o;
}

function close(a, b) {
  if (a === b) return true;
  if (typeof a === 'number' && typeof b === 'number') {
    if (isNaN(a) && isNaN(b)) return true;
    return Math.abs(a - b) <= 1e-3 + 2e-5 * Math.max(Math.abs(a), Math.abs(b));
  }
  return false;
}

function diff(a, b, path) {
  if (close(a, b)) return null;
  if (a === null || b === null || typeof a !== typeof b) return `${path}: ${JSON.stringify(a)?.slice(0, 80)} ≠ ${JSON.stringify(b)?.slice(0, 80)}`;
  if (Array.isArray(a)) {
    if (!Array.isArray(b) || a.length !== b.length) return `${path}: 长度 ${a.length} ≠ ${Array.isArray(b) ? b.length : '非数组'}`;
    for (let i = 0; i < a.length; i++) { const d = diff(a[i], b[i], `${path}[${i}]`); if (d) return d; }
    return null;
  }
  if (typeof a === 'object') {
    const ka = Object.keys(a).filter(k => !SKIP.has(k)).sort(), kb = Object.keys(b).filter(k => !SKIP.has(k)).sort();
    if (JSON.stringify(ka) !== JSON.stringify(kb)) return `${path}: 字段 ${ka} ≠ ${kb}`;
    for (const k of ka) { const d = diff(a[k], b[k], `${path}.${k}`); if (d) return d; }
    return null;
  }
  return `${path}: ${a} ≠ ${b}`;
}

let bad = 0;
for (const it of list) {
  try {
    const atlas = new S.TextureAtlas(fs.readFileSync(it.atlas, 'utf8'));
    const sj = new S.SkeletonJson(new S.AtlasAttachmentLoader(atlas)).readSkeletonData(fs.readFileSync(it.json, 'utf8'));
    const atlas2 = new S.TextureAtlas(fs.readFileSync(it.atlas, 'utf8'));
    const sb = new S.SkeletonBinary(new S.AtlasAttachmentLoader(atlas2)).readSkeletonData(new Uint8Array(fs.readFileSync(it.skel)));
    const d = diff(canon(sj), canon(sb), '');
    // 二进制读出来的骨骼能正常摆姿势、播完每个动作
    const sk = new S.Skeleton(sb), st = new S.AnimationState(new S.AnimationStateData(sb));
    for (const skin of sb.skins) { sk.setSkin(skin); sk.setSlotsToSetupPose(); }
    for (const a of sb.animations) { st.setAnimation(0, a.name, false); for (let t = 0; t <= a.duration + 0.05; t += 1 / 15) { st.update(1 / 15); st.apply(sk); sk.updateWorldTransform(S.Physics.update); } }
    if (d) { bad++; console.log(`${it.name}\t不一致\t${d}`); }
    else console.log(`${it.name}\t一致\t骨骼 ${sb.bones.length} 插槽 ${sb.slots.length} 皮肤 ${sb.skins.length} 动作 ${sb.animations.length}`);
  } catch (e) {
    bad++;
    console.log(`${it.name}\t出错\t${(e && e.stack || e).toString().split('\n').slice(0, 2).join(' | ')}`);
  }
}
process.exitCode = bad ? 1 : 0;
