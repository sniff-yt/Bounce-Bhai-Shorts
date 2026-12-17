extends RefCounted
# Bounce Bhai PLAINS biome: a procedural 3D meadow world around the elimination-race loop (and the backdrop plate
# the 2D race composites). Everything is built from code + primitive meshes (no downloads), tuned by the style genome
# (data/style/shorts.json, see engine/style.py): grass colour / density, tree count, flowers, time of day (sun height
# + warmth), sky tint, fog, hill layers, wood colour.
#
# Budget on software GL (Mesa llvmpipe, no GPU): grass is chunked 16 m tiles of MultiMesh clumps with a visibility
# range (only tiles near the camera draw), trees / rocks / flowers are MultiMeshes too (one draw call per part),
# distant hills + mountains are a handful of low-poly meshes faded by fog.

const TRACK_R := 34.0          # must match engine/elim_race.py track_points(): r = 34 * (1 + 0.22 cos 3t)
const TRACK_K := 0.22
const NEAR_Y := -1.2           # meadow height along the track (the road is raised 1.4-4.6 m above it on supports)

var G: Dictionary
var root: Node3D
var rng := RandomNumberGenerator.new()
var noise := FastNoiseLite.new()
var noise2 := FastNoiseLite.new()
var grass_col := Color(0.36, 0.62, 0.24)

func _init(style: Dictionary, parent: Node3D, seed_: int) -> void:
	G = style
	root = parent
	rng.seed = seed_
	noise.seed = 1234
	noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	noise.frequency = 0.012
	noise2.seed = 99
	noise2.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	noise2.frequency = 0.004
	grass_col = hexc(String(G.get("grass", "5c9e3c")))

static func hexc(h: String) -> Color:
	return Color.html("#" + h)

func gf(k: String, d: float) -> float:
	return float(G.get(k, d))

# ---------------------------------------------------------------- terrain height
func track_dist(x: float, z: float) -> float:
	var th := atan2(z, x)
	var rt := TRACK_R * (1.0 + TRACK_K * cos(3.0 * th))
	return absf(sqrt(x * x + z * z) - rt)

func height(x: float, z: float) -> float:
	var r := sqrt(x * x + z * z)
	var d := track_dist(x, z)
	var near := 1.0 - smoothstep(5.0, 16.0, d)          # 1 along the track corridor
	var roll := noise.get_noise_2d(x, z) * 2.2 + noise.get_noise_2d(x * 3.1, z * 3.1) * 0.35
	var h := lerpf(NEAR_Y + 0.4 + roll, NEAR_Y + roll * 0.12, near)
	if r < TRACK_R * 0.55:                               # the infield dips a little: a bowl you look across
		h -= 0.6 * (1.0 - r / (TRACK_R * 0.55))
	var far := smoothstep(75.0, 190.0, r)                # rolling hills rise toward the horizon
	h += far * (5.0 + 14.0 * (0.5 + 0.5 * noise2.get_noise_2d(x, z)))
	return h

# ---------------------------------------------------------------- build
func build(env_only_plate := false) -> void:
	_environment()
	_terrain()
	_grass()
	_flowers()
	_trees()
	_rocks()
	_hills()

func _environment() -> void:
	var sky_t := hexc(String(G.get("sky_tint", "6fb4ff")))
	var warm := gf("sun_warmth", 0.35)
	var sun_h := gf("sun_height", 42.0)
	var low := 1.0 - smoothstep(15.0, 45.0, sun_h)      # low sun = golden hour tones
	var env := Environment.new()
	var sky := Sky.new()
	var sm := ProceduralSkyMaterial.new()
	sm.sky_top_color = sky_t.darkened(0.25)
	sm.sky_horizon_color = sky_t.lerp(Color(1.0, 0.93, 0.8), 0.55 + 0.25 * warm * low)
	sm.sky_curve = 0.12
	sm.ground_horizon_color = sm.sky_horizon_color
	sm.ground_bottom_color = grass_col.darkened(0.5)
	sm.sun_angle_max = 18.0
	sm.sky_cover = _clouds()
	sm.sky_cover_modulate = Color(1, 1, 1, 0.9)
	sky.sky_material = sm
	env.background_mode = Environment.BG_SKY
	env.sky = sky
	env.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
	env.ambient_light_energy = 0.5
	env.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
	env.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	env.tonemap_exposure = 1.0
	env.glow_enabled = true
	env.glow_intensity = 0.25
	env.glow_bloom = 0.0
	env.glow_hdr_threshold = 1.2
	env.fog_enabled = true
	env.fog_light_color = sm.sky_horizon_color
	env.fog_density = gf("fog", 0.008) * 0.12
	env.fog_sky_affect = 0.0
	env.adjustment_enabled = true
	env.adjustment_saturation = 1.04
	env.adjustment_contrast = 1.05
	var we := WorldEnvironment.new()
	we.environment = env
	root.add_child(we)
	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-sun_h, 35, 0)
	sun.light_energy = 1.0 + 0.2 * (1.0 - low)
	sun.light_color = Color(1, 1, 1).lerp(Color(1.0, 0.78, 0.52), clampf(warm * (0.45 + 0.55 * low), 0.0, 1.0))
	sun.shadow_enabled = true
	sun.directional_shadow_mode = DirectionalLight3D.SHADOW_ORTHOGONAL
	sun.directional_shadow_max_distance = 40.0
	sun.shadow_blur = 1.5
	root.add_child(sun)

func _clouds() -> ImageTexture:
	# equirect cloud cover: soft fbm puffs in a band above the horizon (top = zenith)
	var w := 512; var h := 256
	var img := Image.create(w, h, false, Image.FORMAT_RGBA8)
	var cn := FastNoiseLite.new()
	cn.seed = 7; cn.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH; cn.frequency = 0.05
	cn.fractal_type = FastNoiseLite.FRACTAL_FBM; cn.fractal_octaves = 4
	var R := 80.0
	for y in h:
		var v := float(y) / h                              # 0 zenith .. 0.5 horizon
		var band := smoothstep(0.12, 0.3, v) * (1.0 - smoothstep(0.44, 0.497, v))
		for x in w:
			var a := TAU * x / w                           # sample on a cylinder: seamless around the horizon
			var n := cn.get_noise_3d(cos(a) * R, sin(a) * R, y * 2.8) * 0.5 + 0.5
			img.set_pixel(x, y, Color(1, 1, 1, smoothstep(0.52, 0.78, n) * band))
	return ImageTexture.create_from_image(img)

func _detail_tex() -> ImageTexture:
	var n := FastNoiseLite.new()
	n.seed = 5; n.frequency = 0.08; n.fractal_octaves = 3
	var img := n.get_image(128, 128, false, false, true)
	img.convert(Image.FORMAT_RGB8)
	for y in 128:
		for x in 128:
			var c := img.get_pixel(x, y)
			var l := 0.82 + 0.3 * c.r
			img.set_pixel(x, y, Color(l, l, l))
	img.generate_mipmaps()
	return ImageTexture.create_from_image(img)

func _terrain() -> void:
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	var half := 330.0
	var N := 150
	var cell := 2.0 * half / N
	var dirt := Color(0.50, 0.37, 0.24)
	var dry := grass_col.lerp(Color(0.78, 0.72, 0.38), 0.45)
	var hc := {}
	for j in N + 1:
		for i in N + 1:
			var x := -half + i * cell; var z := -half + j * cell
			hc[j * (N + 1) + i] = height(x, z)
	for j in N:
		for i in N:
			var q := []
			for o in [[0, 0], [1, 0], [1, 1], [0, 1]]:
				var ii: int = i + o[0]; var jj: int = j + o[1]
				var x := -half + ii * cell; var z := -half + jj * cell
				var y: float = hc[jj * (N + 1) + ii]
				var d := track_dist(x, z)
				var n1 := noise.get_noise_2d(x * 2.0, z * 2.0)
				var c := grass_col.darkened(0.22).lerp(dry.darkened(0.1), clampf(0.35 + 0.6 * n1, 0.0, 1.0) * 0.5)
				c = c.darkened(0.12 * (0.5 + 0.5 * noise.get_noise_2d(x * 5.0, z * 5.0)))
				c = c.lerp(dirt, (1.0 - smoothstep(2.0, 6.5, d)) * 0.75)       # worn dirt strip under the supports
				var r := sqrt(x * x + z * z)
				c = c.lerp(c.lerp(Color(0.45, 0.55, 0.42), 0.5), smoothstep(160.0, 300.0, r))
				q.append([Vector3(x, y, z), c, Vector2(x / 3.0, z / 3.0)])
			for k in [0, 1, 2, 0, 2, 3]:
				st.set_color(q[k][1]); st.set_uv(q[k][2]); st.add_vertex(q[k][0])
	st.generate_normals()
	var m := StandardMaterial3D.new()
	m.vertex_color_use_as_albedo = true
	m.vertex_color_is_srgb = true
	m.albedo_texture = _detail_tex()
	m.roughness = 0.95
	m.metallic_specular = 0.2
	m.texture_filter = BaseMaterial3D.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS_ANISOTROPIC
	m.cull_mode = BaseMaterial3D.CULL_DISABLED
	var mi := MeshInstance3D.new()
	mi.mesh = st.commit()
	mi.material_override = m
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	root.add_child(mi)

# ---------------------------------------------------------------- grass (MultiMesh clumps, wind sway shader)
func _blade_clump() -> ArrayMesh:
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	var r := RandomNumberGenerator.new(); r.seed = 3
	for b in 9:
		var a := r.randf() * TAU
		var off := Vector3(r.randf_range(-0.28, 0.28), 0, r.randf_range(-0.28, 0.28))
		var dir := Vector3(cos(a), 0, sin(a))
		var side := Vector3(-dir.z, 0, dir.x)
		var hgt := r.randf_range(0.32, 0.62)
		var lean := dir * r.randf_range(0.05, 0.16)
		var w0 := 0.06
		var p0 := off - side * w0; var p1 := off + side * w0
		var m0 := off - side * w0 * 0.6 + Vector3(0, hgt * 0.55, 0) + lean * 0.35
		var m1 := off + side * w0 * 0.6 + Vector3(0, hgt * 0.55, 0) + lean * 0.35
		var tp := off + Vector3(0, hgt, 0) + lean
		var verts := [[p0, 0.0], [p1, 0.0], [m1, 0.55], [p0, 0.0], [m1, 0.55], [m0, 0.55], [m0, 0.55], [m1, 0.55], [tp, 1.0]]
		for v in verts:
			st.set_uv(Vector2(0, v[1])); st.set_color(Color(1, 1, 1)); st.add_vertex(v[0])
	return st.commit()

const GRASS_SHADER := """
shader_type spatial;
render_mode cull_disabled, specular_disabled;
uniform float wind = 0.16;
varying float tip;
void vertex() {
	tip = UV.y;
	vec3 wp = (MODEL_MATRIX * vec4(0.0, 0.0, 0.0, 1.0)).xyz;
	float s = sin(TIME * 1.7 + wp.x * 0.31 + wp.z * 0.19) + 0.45 * sin(TIME * 3.3 + wp.x * 0.8 - wp.z * 0.5);
	VERTEX.x += s * wind * tip * tip;
	VERTEX.z += s * wind * 0.45 * tip * tip;
	NORMAL = vec3(0.0, 1.0, 0.0);
}
void fragment() {
	vec3 c = pow(COLOR.rgb, vec3(2.2));            // instance colours are authored in sRGB
	ALBEDO = c * mix(0.45, 1.15, tip);
	NORMAL = normalize((VIEW_MATRIX * vec4(0.0, 1.0, 0.0, 0.0)).xyz);   // both blade sides lit like the ground
	ROUGHNESS = 0.92;
}
"""

func _grass() -> void:
	var dens := gf("grass_density", 0.7)
	var mesh := _blade_clump()
	var sh := Shader.new(); sh.code = GRASS_SHADER
	var mat := ShaderMaterial.new(); mat.shader = sh
	var tile := 16.0
	var R := 78.0
	var per_tile := int(16.0 * 16.0 * 2.0 * dens)         # clumps (9 blades each) per tile
	var total := 0
	var ty := -R
	while ty < R:
		var tx := -R
		while tx < R:
			var cx := tx + tile / 2; var cz := ty + tile / 2
			if sqrt(cx * cx + cz * cz) < R:
				var mm := MultiMesh.new()
				mm.transform_format = MultiMesh.TRANSFORM_3D
				mm.use_colors = true
				mm.mesh = mesh
				mm.instance_count = per_tile
				for k in per_tile:
					var x := tx + rng.randf() * tile; var z := ty + rng.randf() * tile
					var s := rng.randf_range(0.75, 1.35) * (1.0 + 0.4 * maxf(0.0, noise.get_noise_2d(x * 3.0, z * 3.0)))
					var b := Basis(Vector3.UP, rng.randf() * TAU).scaled(Vector3(s, s, s))
					mm.set_instance_transform(k, Transform3D(b, Vector3(x, height(x, z) - 0.03, z)))
					var c := grass_col.lerp(Color(0.80, 0.78, 0.36), maxf(0.0, rng.randf() - 0.72) * 1.6)
					mm.set_instance_color(k, c.lightened(rng.randf() * 0.12))
				var mi := MultiMeshInstance3D.new()
				mi.multimesh = mm
				mi.material_override = mat
				mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
				mi.visibility_range_end = 34.0
				mi.visibility_range_end_margin = 6.0
				mi.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_DISABLED
				root.add_child(mi)
				total += per_tile
			tx += tile
		ty += tile
	print("plains: grass clumps ", total)

func _multi(mesh: Mesh, mat: Material, xfs: Array, cols: Array, shadows: bool, vis_end := 0.0) -> void:
	if xfs.is_empty():
		return
	var mm := MultiMesh.new()
	mm.transform_format = MultiMesh.TRANSFORM_3D
	mm.use_colors = true
	mm.mesh = mesh
	mm.instance_count = xfs.size()
	for k in xfs.size():
		mm.set_instance_transform(k, xfs[k])
		mm.set_instance_color(k, cols[k])
	var mi := MultiMeshInstance3D.new()
	mi.multimesh = mm
	mi.material_override = mat
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON if shadows else GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	if vis_end > 0:
		mi.visibility_range_end = vis_end
	root.add_child(mi)

func _vc_mat(rough := 0.9) -> StandardMaterial3D:
	var m := StandardMaterial3D.new()
	m.vertex_color_use_as_albedo = true
	m.vertex_color_is_srgb = true      # colours below are authored in sRGB
	m.roughness = rough
	m.metallic_specular = 0.25
	return m

func _free_spot(rmin: float, rmax: float, dmin: float) -> Vector3:
	for t in 40:
		var a := rng.randf() * TAU
		var r := sqrt(rng.randf_range(rmin * rmin, rmax * rmax))
		var x := cos(a) * r; var z := sin(a) * r
		if track_dist(x, z) > dmin:
			return Vector3(x, height(x, z), z)
	return Vector3(0, -999, 0)

func _flowers() -> void:
	var n := int(2600 * gf("flower_rate", 0.4))
	if n <= 0:
		return
	var sm := SphereMesh.new(); sm.radius = 0.075; sm.height = 0.12; sm.radial_segments = 6; sm.rings = 3
	var pal := [Color(1, 1, 1), Color(1.0, 0.86, 0.2), Color(1.0, 0.45, 0.7), Color(0.75, 0.55, 1.0), Color(1.0, 0.55, 0.25)]
	var xfs := []; var cols := []
	var patch := Vector2.ZERO
	for k in n:
		if k % 40 == 0:     # flowers grow in patches
			var p := _free_spot(6.0, 70.0, 4.5)
			patch = Vector2(p.x, p.z)
		var x := patch.x + rng.randfn(0.0, 2.2); var z := patch.y + rng.randfn(0.0, 2.2)
		xfs.append(Transform3D(Basis(), Vector3(x, height(x, z) + rng.randf_range(0.22, 0.42), z)))
		cols.append(pal[(k / 40 + (1 if rng.randf() < 0.15 else 0)) % pal.size()])
	var m := _vc_mat(0.7)
	m.emission_enabled = true; m.emission = Color(0.12, 0.12, 0.1)
	_multi(sm, m, xfs, cols, false, 60.0)

func _trees() -> void:
	var n := int(gf("tree_count", 18))
	var trunk := CylinderMesh.new(); trunk.top_radius = 0.18; trunk.bottom_radius = 0.28; trunk.height = 1.0; trunk.radial_segments = 7; trunk.rings = 1
	var ball := SphereMesh.new(); ball.radius = 1.0; ball.height = 1.7; ball.radial_segments = 9; ball.rings = 5
	var cone := CylinderMesh.new(); cone.top_radius = 0.0; cone.bottom_radius = 1.0; cone.height = 1.0; cone.radial_segments = 8; cone.rings = 1
	var t_x := []; var t_c := []; var b_x := []; var b_c := []; var c_x := []; var c_c := []
	var leaf := grass_col.darkened(0.25)
	for k in n * 3:          # 1/3 near the loop (inside + outside), 2/3 out on the meadow toward the hills
		var p := _free_spot(4.0, 60.0, 10.0) if k < n else _free_spot(60.0, 150.0, 10.0)
		if p.y < -900:
			continue
		var s := rng.randf_range(0.8, 1.35) * (1.0 if k < n else 1.25)
		var th := rng.randf_range(2.2, 3.4) * s
		t_x.append(Transform3D(Basis().scaled(Vector3(s, th, s)), p + Vector3(0, th / 2, 0)))
		t_c.append(Color(0.42, 0.28, 0.17))
		if rng.randf() < 0.3:     # pine: stacked cones
			for j in 3:
				var cr := (2.1 - j * 0.55) * s; var ch := 2.4 * s
				c_x.append(Transform3D(Basis().scaled(Vector3(cr, ch, cr)), p + Vector3(0, th * 0.75 + j * 1.25 * s + ch / 2, 0)))
				c_c.append(leaf.darkened(0.15 + 0.05 * j).lerp(Color(0.1, 0.3, 0.25), 0.3))
		else:                     # broadleaf: a cluster of faceted blobs
			for j in 4:
				var o := Vector3(rng.randf_range(-1, 1), rng.randf_range(0, 1.1), rng.randf_range(-1, 1)) * 1.1 * s
				var cr := rng.randf_range(1.3, 1.9) * s
				b_x.append(Transform3D(Basis(Vector3.UP, rng.randf() * TAU).scaled(Vector3(cr, cr * 0.9, cr)), p + Vector3(0, th + 0.6 * s, 0) + o))
				b_c.append(leaf.lerp(Color(0.55, 0.7, 0.2), rng.randf() * 0.35).lightened(0.08 * j))
	# bushes: small blobs, near the loop
	for k in n * 2:
		var p := _free_spot(5.0, 75.0, 7.0)
		if p.y < -900:
			continue
		var cr := rng.randf_range(0.6, 1.1)
		b_x.append(Transform3D(Basis(Vector3.UP, rng.randf() * TAU).scaled(Vector3(cr * 1.3, cr * 0.8, cr)), p + Vector3(0, cr * 0.45, 0)))
		b_c.append(leaf.lerp(Color(0.25, 0.45, 0.15), rng.randf() * 0.5))
	_multi(trunk, _vc_mat(), t_x, t_c, true)
	_multi(ball, _vc_mat(), b_x, b_c, true)
	_multi(cone, _vc_mat(), c_x, c_c, true)
	print("plains: trees ", t_x.size(), " canopy parts ", b_x.size() + c_x.size())

func _rocks() -> void:
	var sm := SphereMesh.new(); sm.radius = 1.0; sm.height = 1.5; sm.radial_segments = 6; sm.rings = 4
	var xfs := []; var cols := []
	for k in 34:
		var p := _free_spot(5.0, 90.0, 6.5)
		if p.y < -900:
			continue
		var s := rng.randf_range(0.25, 0.9)
		var b := Basis(Vector3.UP, rng.randf() * TAU) * Basis(Vector3.RIGHT, rng.randf_range(-0.3, 0.3))
		xfs.append(Transform3D(b.scaled(Vector3(s * 1.4, s * 0.8, s)), p + Vector3(0, s * 0.15, 0)))
		var g := rng.randf_range(0.5, 0.68)
		cols.append(Color(g, g * 0.98, g * 0.93))
	_multi(sm, _vc_mat(0.85), xfs, cols, true, 90.0)

func _hills() -> void:
	var layers := int(gf("hills", 3))
	var sm := SphereMesh.new(); sm.radius = 1.0; sm.height = 2.0; sm.radial_segments = 12; sm.rings = 6
	var xfs := []; var cols := []
	for L in layers:
		var r := 230.0 + L * 70.0
		var cnt := 14 + L * 4
		for k in cnt:
			var a := TAU * (k + rng.randf() * 0.6) / cnt
			var rad := rng.randf_range(45.0, 80.0) + L * 15.0
			var hgt := rng.randf_range(16.0, 30.0) + L * 10.0
			xfs.append(Transform3D(Basis().scaled(Vector3(rad, hgt, rad * 0.8)), Vector3(cos(a) * r, -6.0, sin(a) * r)))
			cols.append(grass_col.darkened(0.15 + 0.08 * L).lerp(Color(0.42, 0.55, 0.62), 0.22 * L))
	var cone := CylinderMesh.new(); cone.top_radius = 0.06; cone.bottom_radius = 1.0; cone.height = 1.0; cone.radial_segments = 7; cone.rings = 1
	var mx := []; var mc := []
	if layers >= 2:              # far mountains (fog turns them blue)
		for k in 16:
			var a := TAU * (k + rng.randf() * 0.5) / 16.0
			var rad := rng.randf_range(70.0, 120.0); var hgt := rng.randf_range(70.0, 130.0)
			mx.append(Transform3D(Basis(Vector3.UP, rng.randf() * TAU).scaled(Vector3(rad, hgt, rad)), Vector3(cos(a) * 470.0, hgt / 2 - 10.0, sin(a) * 470.0)))
			mc.append(Color(0.46, 0.52, 0.6).lerp(Color(0.62, 0.6, 0.58), rng.randf() * 0.4))
	var m := _vc_mat(1.0)
	_multi(sm, m, xfs, cols, false)
	_multi(cone, m, mx, mc, false)

# ---------------------------------------------------------------- track dressing (raised on wooden supports)
func supports(frame_at: Callable, glen_s: float, hw: float) -> void:
	var wood := hexc(String(G.get("wood", "8a5a34")))
	var bm := BoxMesh.new(); bm.size = Vector3(1, 1, 1)
	var xfs := []; var cols := []
	var steps := int(glen_s / 3.2)
	for k in steps:
		var F: Array = frame_at.call(glen_s * k / steps)
		var p: Vector3 = F[0]
		for sgn in [-1.0, 1.0]:
			var e: Vector3 = p + F[2] * sgn * (hw - 0.35)
			var g := height(e.x, e.z) - 0.3
			var h := e.y - 0.12 - g
			if h > 0.1:
				xfs.append(Transform3D(Basis.looking_at(F[1], Vector3.UP).scaled(Vector3(0.32, h, 0.32)), Vector3(e.x, g + h / 2, e.z)))
				cols.append(wood.darkened(rng.randf() * 0.15))
		if k % 2 == 0:            # cross beam under the deck
			var bh := 0.28
			var fr: Vector3 = F[2]; var fu: Vector3 = F[3]; var ff: Vector3 = F[1]
			xfs.append(Transform3D(Basis(fr * (hw * 2.0 - 0.4), fu * bh, -ff * 0.3), p - fu * (0.12 + bh / 2)))
			cols.append(wood.darkened(0.2))
	_multi(bm, _vc_mat(0.85), xfs, cols, true)
