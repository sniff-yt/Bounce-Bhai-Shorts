extends Node3D
# Bounce Bhai ELIMINATION RACE renderer. Plays back the plan from engine/elim_race.py frame by frame
# (Movie Maker mode, fixed fps): racing balls follow the planned track positions (fair, pre-decided order),
# knocked-out balls become Jolt rigid bodies and fly off the track, chase camera on the leader.

const BALL_R := 0.55
const ROAD_W := 7.6
const UP := Vector3.UP
const FOV_BASE := 58.0           # cinematic: longer lens than the old 74 (less fish-eye, more depth)
const FOV_SLOWMO := 46.0         # push in while time slows at a knock-out
const OUT_HIDE_F := 75           # frames after a knock-out before the grey ball is hidden (it used to drift back into shot)

var P: Dictionary
var S: Dictionary                # style genome (data/style/shorts.json, clamped in python); {} = the original neon look
var plains_on := false
var plains = null                # plains.gd world builder
var mode := "movie"              # movie | still (one frame -> png) | plate (2D-race backdrop -> png)
var shot_wait := 0
var frames: Array
var n := 0
var fi := 0
var curve: Curve3D
var glen := 1.0
var scale_s := 1.0
var font: FontFile
var U := 1.0                     # UI scale (W / 1080)
var W := 1080
var H := 1920

var balls: Array = []            # MeshInstance3D per ball
var mats: Array = []
var tags: Array = []             # Label3D per ball
var bodies := {}                 # ball idx -> RigidBody3D once knocked out
var out_f := {}                  # ball idx -> frame it is out
var out_order: Array = []
var events_at := {}
var race_end_f := 0
var go_f := 60
var cam: Camera3D
var cam_pos := Vector3.ZERO
var cam_look := Vector3.ZERO
var cam_off := Vector3.ZERO      # camera position relative to the pack (smoothed in pack space: no lag at speed)
var look_off := Vector3.ZERO
var last_pos: Array = []

# UI
var flash: ColorRect
var l_hook: Label
var l_sub: Label
var l_count: Label
var l_lap: Label
var l_left: Label
var l_banner: Label
var l_banner2: Label
var l_win: Label
var end_panel: ColorRect
var l_cta: Label
var sub_pill: Panel
var rows: Array = []
var banner_f := -999
var banner_ball := -1

func _ready() -> void:
	var args := OS.get_cmdline_user_args()
	var pj := ""
	for i in args.size():
		if args[i] == "--plan" and i + 1 < args.size():
			pj = args[i + 1]
	P = JSON.parse_string(FileAccess.get_file_as_string(pj))
	frames = P["frames"]
	n = P["names"].size()
	W = int(P["w"]); H = int(P["h"])
	U = W / 1080.0
	go_f = int(P["count"] * P["fps"])
	race_end_f = int(P["race_end_f"])
	for e in P["events"]:
		var f := int(e["f"])
		if not events_at.has(f):
			events_at[f] = []
		events_at[f].append(e)
		if e["type"] == "out":
			out_f[int(e["ball"])] = f
	font = FontFile.new()
	font.load_dynamic_font(P["font"])
	S = P.get("style", {})
	plains_on = String(S.get("theme", "neon")) == "plains"
	mode = String(P.get("mode", "movie"))
	var t0 := Time.get_ticks_msec()
	_build_world()
	if mode == "plate":
		_plate_camera()
		print("plains plate world built in %d ms" % (Time.get_ticks_msec() - t0))
		return
	_build_track()
	_build_balls()
	_build_ui()
	print("world built in %d ms" % (Time.get_ticks_msec() - t0))
	cam = Camera3D.new()
	cam.keep_aspect = Camera3D.KEEP_WIDTH
	cam.fov = FOV_BASE
	cam.far = 900.0 if plains_on else 400.0
	add_child(cam)
	cam.current = true
	get_viewport().scaling_3d_scale = float(P.get("s3d", 1.0))
	_apply(0, true)
	if mode == "still":
		fi = 0
		while fi < int(P.get("still_f", 0)):
			fi += 1
			_apply(fi, false)

func _plate_camera() -> void:
	# backdrop plate for the 2D race: standing in the meadow looking out over it to the hills (no track / balls / UI)
	cam = Camera3D.new()
	cam.keep_aspect = Camera3D.KEEP_WIDTH
	cam.fov = 64.0
	cam.far = 900.0
	add_child(cam)
	cam.current = true
	var p := Vector3(-6.0, 0.0, 50.0)          # just outside the loop, looking outward over the meadow
	p.y = plains.height(p.x, p.z) + 3.6
	cam.global_position = p
	cam.look_at(p + Vector3(0.1, -0.1, 1.0), UP)

func _snapshot() -> void:
	await RenderingServer.frame_post_draw
	var img := get_viewport().get_texture().get_image()
	var out := String(P.get("still_out", "/tmp/still.png"))
	if out.ends_with(".jpg"):
		img.save_jpg(out, 0.92)
	else:
		img.save_png(out)
	print("saved ", out)
	get_tree().quit()

func col(i: int) -> Color:
	var c: Array = P["cols"][i]
	return Color(c[0] / 255.0, c[1] / 255.0, c[2] / 255.0)

# ---------------------------------------------------------------- world
func _build_world() -> void:
	if plains_on:
		plains = load("res://plains.gd").new(S, self, int(P.get("seed", 1)))
		plains.build()
		var sb2 := StaticBody3D.new()       # meadow collider for knocked-out balls (the meadow is ~NEAR_Y along the loop)
		var cs2 := CollisionShape3D.new()
		var wb := WorldBoundaryShape3D.new()
		wb.plane = Plane(Vector3.UP, plains.NEAR_Y + 0.15)
		cs2.shape = wb
		sb2.add_child(cs2)
		var pm2 := PhysicsMaterial.new(); pm2.bounce = 0.35; pm2.friction = 0.8
		sb2.physics_material_override = pm2
		add_child(sb2)
		return
	var env := Environment.new()
	var sky := Sky.new()
	var sm := ProceduralSkyMaterial.new()
	sm.sky_top_color = Color(0.02, 0.03, 0.12)
	sm.sky_horizon_color = Color(0.55, 0.16, 0.50)
	sm.ground_horizon_color = Color(0.30, 0.10, 0.32)
	sm.ground_bottom_color = Color(0.02, 0.02, 0.05)
	sm.sun_angle_max = 20.0
	sky.sky_material = sm
	env.background_mode = Environment.BG_SKY
	env.sky = sky
	env.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
	env.ambient_light_energy = 0.55
	env.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
	env.tonemap_mode = Environment.TONE_MAPPER_ACES
	env.tonemap_exposure = 1.0
	env.glow_enabled = true
	env.glow_intensity = 0.7
	env.glow_strength = 1.1
	env.glow_bloom = 0.02
	env.glow_hdr_threshold = 1.0
	env.glow_blend_mode = Environment.GLOW_BLEND_MODE_SCREEN
	env.fog_enabled = true
	env.fog_light_color = Color(0.12, 0.06, 0.20)
	env.fog_density = 0.004
	env.adjustment_enabled = true
	env.adjustment_saturation = 1.18
	env.adjustment_contrast = 1.08
	var we := WorldEnvironment.new()
	we.environment = env
	add_child(we)
	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-48, 35, 0)
	sun.light_energy = 1.4
	sun.light_color = Color(0.85, 0.9, 1.0)
	sun.shadow_enabled = true
	sun.directional_shadow_mode = DirectionalLight3D.SHADOW_ORTHOGONAL
	sun.directional_shadow_max_distance = 45.0
	add_child(sun)
	# ground: big checker plane + static collider for knocked-out balls
	var g := MeshInstance3D.new()
	var pm := PlaneMesh.new()
	pm.size = Vector2(600, 600)
	g.mesh = pm
	var gm := StandardMaterial3D.new()
	gm.albedo_texture = _checker(Color(0.07, 0.08, 0.15), Color(0.10, 0.11, 0.20), 8)
	gm.uv1_scale = Vector3(60, 60, 1)
	gm.roughness = 0.35
	gm.metallic_specular = 0.7
	gm.texture_filter = BaseMaterial3D.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS_ANISOTROPIC
	g.material_override = gm
	add_child(g)
	var sb := StaticBody3D.new()
	var cs := CollisionShape3D.new()
	cs.shape = WorldBoundaryShape3D.new()
	sb.add_child(cs)
	var pmat := PhysicsMaterial.new()
	pmat.bounce = 0.45
	pmat.friction = 0.6
	sb.physics_material_override = pmat
	add_child(sb)

func _checker(a: Color, b: Color, cells: int) -> ImageTexture:
	var img := Image.create(64, 64, true, Image.FORMAT_RGB8)
	var c := 64 / cells
	for y in 64:
		for x in 64:
			img.set_pixel(x, y, a if ((x / c) + (y / c)) % 2 == 0 else b)
	img.generate_mipmaps()
	return ImageTexture.create_from_image(img)

# ---------------------------------------------------------------- track
func frame_at(s: float) -> Array:
	var d := fposmod(s * scale_s, glen)
	var p := curve.sample_baked(d, true)
	var p2 := curve.sample_baked(fposmod(d + 0.6, glen), true)
	var p1 := curve.sample_baked(fposmod(d - 0.6, glen), true)
	var fwd := (p2 - p1).normalized()
	var right := fwd.cross(UP).normalized()
	var up := right.cross(fwd).normalized()
	return [p, fwd, right, up]

func _build_track() -> void:
	curve = Curve3D.new()
	curve.bake_interval = 0.25
	for q in P["track"]:
		curve.add_point(Vector3(q[0], q[1], q[2]))
	var q0: Array = P["track"][0]
	curve.add_point(Vector3(q0[0], q0[1], q0[2]))
	glen = curve.get_baked_length()
	scale_s = glen / float(P["track_len"])
	var road := SurfaceTool.new(); road.begin(Mesh.PRIMITIVE_TRIANGLES)
	var skirt := SurfaceTool.new(); skirt.begin(Mesh.PRIMITIVE_TRIANGLES)
	var neon_a := SurfaceTool.new(); neon_a.begin(Mesh.PRIMITIVE_TRIANGLES)
	var neon_b := SurfaceTool.new(); neon_b.begin(Mesh.PRIMITIVE_TRIANGLES)
	var steps := int(glen / 1.0)
	var hw := ROAD_W / 2.0
	for k in steps:
		var s0 := glen * k / steps / scale_s
		var s1 := glen * (k + 1) / steps / scale_s
		var A := frame_at(s0); var B := frame_at(s1)
		var aL: Vector3 = A[0] - A[2] * hw; var aR: Vector3 = A[0] + A[2] * hw
		var bL: Vector3 = B[0] - B[2] * hw; var bR: Vector3 = B[0] + B[2] * hw
		var v0 := float(k) / 3.0; var v1 := float(k + 1) / 3.0
		_quad(road, aL, aR, bR, bL, Vector2(0, v0), Vector2(1, v0), Vector2(1, v1), Vector2(0, v1))
		for side in [[aL, bL, -1.0], [aR, bR, 1.0]]:
			var a: Vector3 = side[0]; var b: Vector3 = side[1]
			var sk := 0.0 if not plains_on else 0.55     # plains: a wooden fascia board, the deck stands on posts
			_quad(skirt, Vector3(a.x, a.y - sk if plains_on else 0.0, a.z), a, b, Vector3(b.x, b.y - sk if plains_on else 0.0, b.z), Vector2.ZERO, Vector2.ZERO, Vector2.ZERO, Vector2.ZERO)
			# neon barrier: a low glowing rail on each edge (alternating colours along the lap)
			var rh := Vector3(0, 0.45, 0)
			var st: SurfaceTool = neon_a if (k / 4) % 2 == 0 else neon_b
			var off: Vector3 = (A[2] if side[2] > 0 else -A[2]) * 0.18
			_quad(st, a + rh, a + rh + off, b + rh + off, b + rh, Vector2.ZERO, Vector2.ZERO, Vector2.ZERO, Vector2.ZERO)
			_quad(st, a, a + rh, b + rh, b, Vector2.ZERO, Vector2.ZERO, Vector2.ZERO, Vector2.ZERO)
	var rm := StandardMaterial3D.new()
	rm.albedo_texture = _road_tex()
	rm.roughness = 0.45
	rm.metallic_specular = 0.6
	rm.cull_mode = BaseMaterial3D.CULL_DISABLED
	rm.texture_filter = BaseMaterial3D.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS_ANISOTROPIC
	if plains_on:      # daylight asphalt: matte, so it doesn't mirror the bright sky (keeps the balls the brightest thing)
		rm.roughness = 0.85
		rm.metallic_specular = 0.3
	_add_mesh(road, rm, true)
	var km := StandardMaterial3D.new()
	km.albedo_color = Color(0.20, 0.18, 0.28) if not plains_on else Color.html("#" + String(S.get("wood", "8a5a34"))).darkened(0.1)
	km.roughness = 0.7
	km.cull_mode = BaseMaterial3D.CULL_DISABLED
	_add_mesh(skirt, km, false)
	var rails := [[neon_a, Color(0.1, 0.95, 1.0)], [neon_b, Color(1.0, 0.25, 0.85)]]
	if plains_on:      # daylight: painted red / white kerb rails, no neon
		rails = [[neon_a, Color(0.95, 0.95, 0.92)], [neon_b, Color(0.85, 0.12, 0.14)]]
	for pair in rails:
		var nm := StandardMaterial3D.new()
		nm.albedo_color = pair[1]
		nm.emission_enabled = not plains_on
		nm.emission = pair[1]
		nm.emission_energy_multiplier = 2.6
		nm.cull_mode = BaseMaterial3D.CULL_DISABLED
		_add_mesh(pair[0], nm, false)
	# start / finish line + gantry
	var F := frame_at(0.0)
	var line := MeshInstance3D.new()
	var lm := PlaneMesh.new(); lm.size = Vector2(ROAD_W, 1.6)
	line.mesh = lm
	var lmat := StandardMaterial3D.new()
	lmat.albedo_texture = _checker(Color(0.95, 0.95, 0.95), Color(0.05, 0.05, 0.05), 8)
	lmat.uv1_scale = Vector3(4, 1, 1)
	lmat.texture_filter = BaseMaterial3D.TEXTURE_FILTER_NEAREST
	line.material_override = lmat
	add_child(line)
	line.global_transform = Transform3D(Basis(F[2], F[3], -F[1]), F[0] + F[3] * 0.03)
	var arch_m := StandardMaterial3D.new()
	arch_m.albedo_color = Color(1.0, 0.8, 0.2); arch_m.emission_enabled = true
	arch_m.emission = Color(1.0, 0.75, 0.2); arch_m.emission_energy_multiplier = 1.8
	for sgn in [-1.0, 1.0]:
		var post := MeshInstance3D.new(); var bm := BoxMesh.new(); bm.size = Vector3(0.35, 5.0, 0.35)
		post.mesh = bm; post.material_override = arch_m; add_child(post)
		post.global_position = F[0] + F[2] * sgn * (hw + 0.5) + Vector3(0, 2.5, 0)
	var top := MeshInstance3D.new(); var tb := BoxMesh.new(); tb.size = Vector3(ROAD_W + 1.4, 0.6, 0.35)
	top.mesh = tb; top.material_override = arch_m; add_child(top)
	top.global_transform = Transform3D(Basis(F[2], UP, F[2].cross(UP)), F[0] + Vector3(0, 5.0, 0))
	if plains_on:
		arch_m.emission_energy_multiplier = 0.4
		plains.supports(Callable(self, "frame_at"), float(P["track_len"]), hw)
		return
	# glowing pylons around the outside for depth and speed cues
	var pyl := StandardMaterial3D.new()
	pyl.albedo_color = Color(0.9, 0.9, 1.0); pyl.emission_enabled = true
	pyl.emission = Color(0.5, 0.7, 1.0); pyl.emission_energy_multiplier = 0.9
	for k in 36:
		var Fk := frame_at(float(P["track_len"]) * k / 36.0)
		var py := MeshInstance3D.new(); var cm := CylinderMesh.new()
		cm.top_radius = 0.15; cm.bottom_radius = 0.22; cm.height = 3.0 + 2.0 * (k % 3)
		py.mesh = cm; py.material_override = pyl; add_child(py)
		var outw := Vector3(Fk[0].x, 0, Fk[0].z).normalized()   # loop is star-shaped around the origin: outward is clear
		py.global_position = Vector3(Fk[0].x, cm.height / 2.0, Fk[0].z) + outw * (hw + 7.0 + 3.0 * (k % 2))

func _quad(st: SurfaceTool, a: Vector3, b: Vector3, c: Vector3, d: Vector3, ua: Vector2, ub: Vector2, uc: Vector2, ud: Vector2) -> void:
	st.set_uv(ua); st.add_vertex(a)
	st.set_uv(uc); st.add_vertex(c)
	st.set_uv(ub); st.add_vertex(b)
	st.set_uv(ua); st.add_vertex(a)
	st.set_uv(ud); st.add_vertex(d)
	st.set_uv(uc); st.add_vertex(c)

func _add_mesh(st: SurfaceTool, m: Material, shadows: bool) -> void:
	st.generate_normals()
	var mi := MeshInstance3D.new()
	mi.mesh = st.commit()
	mi.material_override = m
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON if shadows else GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	add_child(mi)

func _road_tex() -> ImageTexture:
	var img := Image.create(128, 128, true, Image.FORMAT_RGB8)
	for y in 128:
		for x in 128:
			var c := Color(0.17, 0.17, 0.21)
			if x < 5 or x > 122:
				c = Color(0.95, 0.95, 0.95) if (y / 32) % 2 == 0 else Color(0.9, 0.15, 0.2)
			elif abs(x - 64) < 2 and (y / 16) % 2 == 0:
				c = Color(0.85, 0.85, 0.8)
			else:
				var nse := (hash(x * 131 + y * 7) % 100) / 100.0
				c = c.lightened(nse * 0.06)
			img.set_pixel(x, y, c)
	img.generate_mipmaps()
	return ImageTexture.create_from_image(img)

# ---------------------------------------------------------------- balls
func _ball_tex(c: Color) -> ImageTexture:
	var img := Image.create(128, 64, true, Image.FORMAT_RGB8)
	for y in 64:
		for x in 128:
			var p := c
			if abs(y - 32) < 5:
				p = Color(1, 1, 1)
			elif (x / 16) % 2 == 0 and abs(y - 32) > 18:
				p = c.darkened(0.25)
			img.set_pixel(x, y, p)
	img.generate_mipmaps()
	return ImageTexture.create_from_image(img)

func _build_balls() -> void:
	var sm := SphereMesh.new()
	sm.radius = BALL_R; sm.height = BALL_R * 2; sm.radial_segments = 48; sm.rings = 24
	for i in n:
		var m := StandardMaterial3D.new()
		m.albedo_texture = _ball_tex(col(i))
		m.metallic = 0.15
		m.roughness = 0.08 / float(S.get("ball_gloss", 1.0))
		m.metallic_specular = 0.9
		m.emission_enabled = true
		m.emission = col(i)
		m.emission_energy_multiplier = 0.35 * float(S.get("ball_glow", 1.0)) * (0.5 if plains_on else 1.0)
		var b := MeshInstance3D.new()
		b.mesh = sm
		b.material_override = m
		add_child(b)
		var hull := float(S.get("ball_hull", 0.0))
		if hull > 0.0:     # inverted-hull ink outline: a crisp dark edge so the colour reads against grass and sky
			var hm := SphereMesh.new()
			hm.radius = BALL_R * (1.0 + hull); hm.height = hm.radius * 2; hm.radial_segments = 32; hm.rings = 16
			var hmat := StandardMaterial3D.new()
			hmat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
			hmat.albedo_color = Color(0.03, 0.02, 0.06)
			hmat.cull_mode = BaseMaterial3D.CULL_FRONT
			var hi := MeshInstance3D.new(); hi.mesh = hm; hi.material_override = hmat
			hi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
			b.add_child(hi)
		var t := Label3D.new()
		t.text = P["names"][i]
		t.font = font
		t.font_size = 60
		t.outline_size = 18
		t.pixel_size = 0.009
		t.modulate = col(i).lightened(0.25)
		t.outline_modulate = Color(0, 0, 0, 0.9)
		t.billboard = BaseMaterial3D.BILLBOARD_ENABLED
		t.no_depth_test = true
		t.fixed_size = false
		add_child(t)
		balls.append(b); mats.append(m); tags.append(t); last_pos.append(Vector3.ZERO)

func _ball_xf(i: int, row: Dictionary) -> Transform3D:
	var s: float = row["s"][i]
	var F := frame_at(s)
	var pos: Vector3 = F[0] + F[2] * float(row["x"][i]) + F[3] * BALL_R
	var bas := Basis.looking_at(F[1], F[3]) * Basis(Vector3.RIGHT, -s * scale_s / BALL_R)
	return Transform3D(bas, pos)

func _knock_out(i: int, row: Dictionary, f: int) -> void:
	var b: MeshInstance3D = balls[i]
	var xf := b.global_transform
	var F := frame_at(row["s"][i])
	var rb := RigidBody3D.new()
	var cs := CollisionShape3D.new(); var sh := SphereShape3D.new(); sh.radius = BALL_R; cs.shape = sh
	rb.add_child(cs)
	var pm := PhysicsMaterial.new(); pm.bounce = 0.55; pm.friction = 0.5
	rb.physics_material_override = pm
	rb.mass = 1.0
	add_child(rb)
	rb.global_transform = xf
	remove_child(b); rb.add_child(b); b.transform = Transform3D.IDENTITY
	# launch at the ball's REAL planned speed (the old fixed track_len/7 made it lurch), outward and away from the camera
	var pr0: Dictionary = frames[maxi(0, f - 1)]
	var dt := maxf(0.001, float(row["t"]) - float(pr0["t"]))
	var speed := clampf((float(row["s"][i]) - float(pr0["s"][i])) / dt * scale_s, 0.0, 60.0)
	var side: float = (F[2] as Vector3).dot(xf.origin - cam_pos)
	side = 1.0 if side >= 0.0 else -1.0
	rb.linear_velocity = (F[1] as Vector3) * speed * 0.8 + (F[2] as Vector3) * side * 7.0 + UP * 6.5
	rb.angular_velocity = (F[2] as Vector3) * (-speed / BALL_R) * 0.6 + Vector3(randf_range(-4, 4), randf_range(-4, 4), randf_range(-4, 4))
	bodies[i] = rb
	out_order.append(i)
	# burst of shards in the ball's colour (CPU particles, physics-free, slow-mo friendly)
	var pr := CPUParticles3D.new()
	pr.one_shot = true; pr.explosiveness = 1.0; pr.amount = 70; pr.lifetime = 1.6
	pr.direction = Vector3.UP; pr.spread = 180.0
	pr.initial_velocity_min = 4.0; pr.initial_velocity_max = 11.0
	pr.gravity = Vector3(0, -14, 0)
	pr.scale_amount_min = 0.6; pr.scale_amount_max = 1.4
	var pmesh := BoxMesh.new(); pmesh.size = Vector3(0.14, 0.14, 0.14)
	var pmat := StandardMaterial3D.new(); pmat.albedo_color = col(i); pmat.emission_enabled = true
	pmat.emission = col(i); pmat.emission_energy_multiplier = 2.5
	pmesh.material = pmat
	pr.mesh = pmesh
	add_child(pr)
	pr.global_position = xf.origin
	pr.emitting = true

func _confetti(at: Vector3) -> void:
	for k in 3:
		var pr := CPUParticles3D.new()
		pr.one_shot = true; pr.explosiveness = 0.85; pr.amount = 90; pr.lifetime = 3.0
		pr.direction = Vector3.UP; pr.spread = 55.0
		pr.initial_velocity_min = 8.0; pr.initial_velocity_max = 16.0
		pr.gravity = Vector3(0, -6, 0); pr.damping_min = 1.5; pr.damping_max = 3.0
		pr.angular_velocity_min = -400; pr.angular_velocity_max = 400
		var qm := QuadMesh.new(); qm.size = Vector2(0.22, 0.12)
		var m := StandardMaterial3D.new()
		m.albedo_color = [Color(1, 0.85, 0.1), Color(1, 0.3, 0.6), Color(0.3, 0.9, 1)][k]
		m.emission_enabled = true; m.emission = m.albedo_color; m.emission_energy_multiplier = 1.5
		m.cull_mode = BaseMaterial3D.CULL_DISABLED
		qm.material = m
		pr.mesh = qm
		add_child(pr)
		pr.global_position = at + Vector3(randf_range(-2, 2), 0.5, randf_range(-2, 2))
		pr.emitting = true

# ---------------------------------------------------------------- UI
func _label(txt: String, size: float, c: Color, y: float, outline := 14.0) -> Label:
	var l := Label.new()
	var ls := LabelSettings.new()
	ls.font = font
	if txt.length() > 0:
		size = minf(size, 1000.0 / (0.66 * txt.length()))
	ls.font_size = int(size * U)
	ls.font_color = c
	ls.outline_size = int(outline * U)
	ls.outline_color = Color(0, 0, 0, 0.95)
	ls.shadow_size = int(6 * U)
	ls.shadow_color = Color(0, 0, 0, 0.5)
	ls.shadow_offset = Vector2(0, 5 * U)
	l.label_settings = ls
	l.text = txt
	l.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	l.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	l.position = Vector2(0, y * U - size * U)
	l.size = Vector2(W, size * 2 * U)
	l.pivot_offset = l.size / 2
	return l

func _fit(l: Label, txt: String, base: float) -> void:
	if l.text == txt:
		return
	l.text = txt
	l.label_settings.font_size = int(minf(base, 1000.0 / (0.66 * maxf(1.0, txt.length()))) * U)

func _build_ui() -> void:
	var cl := CanvasLayer.new()
	add_child(cl)
	flash = ColorRect.new(); flash.color = Color(1, 1, 1, 0); flash.size = Vector2(W, H); cl.add_child(flash)
	l_hook = _label(P["hook"], 104, Color(1, 0.9, 0.25), 330, 18); cl.add_child(l_hook)
	l_sub = _label(P["hook_sub"], 52, Color(1, 1, 1), 450); cl.add_child(l_sub)
	l_count = _label("", 230, Color(1, 1, 1), 860, 24); cl.add_child(l_count)
	l_lap = _label("", 64, Color(1, 1, 1), 150); cl.add_child(l_lap)
	l_left = _label("", 40, Color(1, 0.85, 0.3), 225, 10); cl.add_child(l_left)
	l_banner = _label("", 150, Color(1, 1, 1), 1230, 22); cl.add_child(l_banner)
	l_banner2 = _label("", 54, Color(1, 1, 1), 1370); cl.add_child(l_banner2)
	l_win = _label("", 110, Color(1, 1, 1), 480, 20); cl.add_child(l_win)
	end_panel = ColorRect.new(); end_panel.color = Color(0.02, 0.02, 0.06, 0); end_panel.size = Vector2(W, H); cl.add_child(end_panel)
	l_cta = _label(P["cta"], 50, Color(0.9, 0.9, 1.0), 1180); cl.add_child(l_cta)
	sub_pill = Panel.new()
	var sbx := StyleBoxFlat.new(); sbx.bg_color = Color(0.9, 0.12, 0.16); sbx.set_corner_radius_all(int(28 * U))
	sub_pill.add_theme_stylebox_override("panel", sbx)
	sub_pill.position = Vector2(290 * U, 1300 * U); sub_pill.size = Vector2(500 * U, 96 * U)
	cl.add_child(sub_pill)
	var ls := _label("SUBSCRIBE", 56, Color(1, 1, 1), 48, 0)
	ls.size = Vector2(500 * U, 96 * U); ls.position = Vector2(0, 0)
	sub_pill.add_child(ls)
	for i in n:
		var r := _label("", 40, col(i).lightened(0.2), 0, 10)
		r.horizontal_alignment = HORIZONTAL_ALIGNMENT_LEFT
		r.position = Vector2(40 * U, (300 + i * 60) * U)
		r.size = Vector2(520 * U, 56 * U)
		cl.add_child(r)
		rows.append(r)

# ---------------------------------------------------------------- per-frame playback
func _process(_d: float) -> void:
	if mode != "movie":
		shot_wait += 1
		if shot_wait == 3:       # a few frames so shadows / multimesh uploads settle, then grab one image
			_snapshot()
		return
	fi += 1
	if fi >= frames.size():
		get_tree().quit()
		return
	_apply(fi, false)

func _alive(f: int) -> Array:
	var a := []
	for i in n:
		if not out_f.has(i) or f < out_f[i]:
			a.append(i)
	return a

func _apply(f: int, snap: bool) -> void:
	var row: Dictionary = frames[f]
	Engine.time_scale = float(row["w"])
	if events_at.has(f):
		for e in events_at[f]:
			if e["type"] == "out":
				_knock_out(int(e["ball"]), row, f)
				banner_f = f; banner_ball = int(e["ball"])
			elif e["type"] == "win":
				_confetti(balls[int(e["ball"])].global_position)
	for i in n:
		if bodies.has(i):
			var m: StandardMaterial3D = mats[i]
			var k := clampf((f - out_f[i]) / 40.0, 0.0, 1.0)
			m.albedo_color = Color(1, 1, 1).lerp(Color(0.35, 0.35, 0.38), k)
			m.emission_energy_multiplier = 0.35 * (1.0 - k)
			tags[i].global_position = bodies[i].global_position + Vector3(0, 1.3, 0)
			tags[i].modulate.a = 1.0 - k
			if f - out_f[i] > OUT_HIDE_F:
				bodies[i].visible = false
				tags[i].visible = false
			continue
		balls[i].global_transform = _ball_xf(i, row)
		tags[i].global_position = balls[i].global_position + Vector3(0, 1.2 + 0.5 * (i % 3), 0)   # 3 heights: bunched names overlapped
	_camera(f, row, snap)
	_hud(f, row)

func _camera(f: int, row: Dictionary, snap: bool) -> void:
	# Cinematic camera: slow, damped moves (no whips), a long lens, a few shot types per lap, a slow push-in during
	# slow-mo, and it never parks on the racing line (the old KO shot sat 4.5 m off centre on a 7.6 m road, so the pack
	# drove through the lens, and it froze while the pack raced on).
	var alive := _alive(f)
	var lead: int = alive[0]
	for i in alive:
		if row["s"][i] > row["s"][lead]: lead = i
	var smid := 0.0
	for i in alive: smid += float(row["s"][i])
	smid /= alive.size()
	var anchor := 0.5 * float(row["s"][lead]) + 0.5 * smid
	var want: Vector3
	var look: Vector3
	var k := 0.07
	var kl := 0.12
	var focus := -1
	var fd := 0
	for i in out_f:
		var d: int = f - int(out_f[i])
		if d > -36 and d < 60 and f < race_end_f:
			focus = i; fd = d
	var t := float(row["t"])
	var sway := Vector3(sin(t * 0.9) * 0.25, sin(t * 1.3 + 1.0) * 0.15, 0.0)    # gentle handheld drift
	if f < go_f:
		# opening crane: high and wide over the grid, settling down behind the pack
		var a := float(f) / go_f
		a = a * a * (3.0 - 2.0 * a)
		var F0 := frame_at(anchor)
		want = F0[0] - F0[1] * lerpf(30.0, 9.0, a) + Vector3(0, lerpf(20.0, 4.2, a), 0) + F0[2] * lerpf(10.0, 1.5, a)
		look = F0[0] + F0[1] * 5.0
		k = 1.0; kl = 1.0
	elif f >= race_end_f:
		# victory: crane over the winner to a FRONT view (arch behind it) and orbit slowly round to the side; starting
		# behind made the orbit swing through the arch posts just past the line
		var wi: int = int(P["order"][P["order"].size() - 1])
		var wp: Vector3 = balls[wi].global_position
		var Fw := frame_at(row["s"][wi])
		var ang := minf((f - race_end_f) * 0.012, 1.5)
		var hgt := lerpf(4.0, 2.2, clampf(ang / 1.5, 0.0, 1.0))
		hgt += 5.0 * (1.0 - clampf((f - race_end_f) / 50.0, 0.0, 1.0))   # crane up and over the arch beam (~5 m)
		want = wp + Fw[1] * cos(ang) * 9.0 + Fw[2] * sin(ang) * 9.0 + Vector3(0, hgt, 0)
		look = wp + Vector3(0, 0.5, 0)
		k = 0.06; kl = 0.15
	elif focus >= 0:
		# knock-out: a wide, raised shot off the road edge on the side away from the loser, travelling with the pack,
		# then tilting to follow the loser as it is launched
		var Ff := frame_at(anchor)
		var lx := float(row["x"][focus])
		var side := -1.0 if lx >= 0.0 else 1.0
		# high three-quarter crane over the far lanes: above the 5 m finish arch, clear of its posts (hw + 0.5)
		want = Ff[0] + Ff[2] * side * 2.6 - Ff[1] * 7.0 + Vector3(0, 6.6, 0)
		if fd < 0:
			look = balls[focus].global_position.lerp(Ff[0], 0.35) + Vector3(0, 0.4, 0)
		else:
			var bp: Vector3 = bodies[focus].global_position if bodies.has(focus) else balls[focus].global_position
			look = bp.lerp(Ff[0], clampf(fd / 60.0, 0.0, 0.6))
		k = 0.06; kl = 0.1
	else:
		# racing: shot changes on a per-lap rhythm (chase, low side dolly, front tracking), blended by the damping
		var laps := int(P["laps"])
		var lap_len := float(P["track_len"])
		var ph := fposmod(anchor / lap_len, 1.0)
		var shot := 0
		if ph > 0.28 and ph < 0.48: shot = 1
		elif ph > 0.6 and ph < 0.75 and laps > 0: shot = 2
		var Fc := frame_at(anchor)
		if shot == 0:
			var Fb := frame_at(anchor - 7.0)
			want = Fb[0] + Vector3(0, 3.1, 0) + sway
			look = frame_at(anchor + 4.0)[0] + Vector3(0, 0.9, 0)
		elif shot == 1:
			want = Fc[0] + Fc[2] * (ROAD_W * 0.5 + 5.0) - Fc[1] * 2.0 + Vector3(0, 1.6, 0) + sway
			look = Fc[0] + Fc[1] * 1.5 + Vector3(0, 0.6, 0)
		else:
			var Fa := frame_at(anchor + 11.0)
			want = Fa[0] + Fa[2] * 2.0 + Vector3(0, 2.6, 0) + sway
			look = Fc[0] + Vector3(0, 0.7, 0)
	# damp the shot RELATIVE to the pack, not in world space: world-space damping made the camera trail ~8 m behind
	# at race speed (balls tiny) and drag through the finish arch; this keeps transitions smooth with no lag
	var A: Vector3 = frame_at(anchor)[0]
	if snap:
		cam_off = want - A; look_off = look - A
	else:
		cam_off = cam_off.lerp(want - A, k)
		look_off = look_off.lerp(look - A, kl)
	cam_pos = A + cam_off; cam_look = A + look_off
	cam.global_position = cam_pos
	if cam_pos.distance_to(cam_look) > 0.05:
		cam.look_at(cam_look, UP)
	var w := float(row["w"])
	var fov_want := lerpf(FOV_SLOWMO, FOV_BASE, clampf((w - 0.2) / 0.8, 0.0, 1.0))
	cam.fov = fov_want if snap else lerpf(cam.fov, fov_want, 0.08)
	for i in n:                      # keep name tags a steady size on screen, close-ups included
		var tg: Label3D = tags[i]
		tg.pixel_size = clampf(0.0009 * cam_pos.distance_to(tg.global_position) * (cam.fov / 74.0), 0.003, 0.012)

func _hud(f: int, row: Dictionary) -> void:
	var laps := int(P["laps"])
	var alive := _alive(f)
	# hook + countdown
	var ha := clampf(1.0 - (f - go_f - 10) / 12.0, 0.0, 1.0)
	l_hook.modulate.a = ha; l_sub.modulate.a = ha
	if f < go_f + 20:
		var secs := int(ceil((go_f - f) / float(P["fps"])))
		l_count.text = "GO!" if f >= go_f else str(secs)
		var ph: float = float((go_f - f) % int(P["fps"])) / P["fps"] if f < go_f else 1.0 - (f - go_f) / 20.0
		l_count.modulate.a = clampf(ph * 1.6, 0.0, 1.0)
		l_count.scale = Vector2.ONE * (1.0 + 0.4 * (1.0 - ph))
		l_count.label_settings.font_color = Color(0.4, 1, 0.5) if f >= go_f else Color(1, 1, 1)
	else:
		l_count.text = ""
	# lap counter + standings
	var lap := laps - (alive.size() - 1) + 1
	if f >= go_f and f < race_end_f:
		l_lap.text = "FINAL LAP!" if lap >= laps else "LAP %d / %d" % [lap, laps]
		l_left.text = "%d BALLS LEFT  ·  LAST ONE OUT!" % alive.size()
		l_lap.label_settings.font_color = Color(1, 0.35, 0.3) if lap >= laps else Color(1, 1, 1)
	else:
		l_lap.text = ""; l_left.text = ""
	var srt := alive.duplicate()
	srt.sort_custom(func(a, b): return row["s"][a] > row["s"][b])
	var show := f >= go_f and f < race_end_f
	for r in n:
		var lbl: Label = rows[r]
		lbl.modulate.a = clampf((f - go_f - 22) / 10.0, 0.0, 1.0) if show else 0.0
		if r < srt.size():
			var i: int = srt[r]
			lbl.text = "%d  %s" % [r + 1, P["names"][i]]
			lbl.label_settings.font_color = col(i).lightened(0.2)
		else:
			var j: int = out_order[out_order.size() - 1 - (r - srt.size())] if r - srt.size() < out_order.size() else -1
			lbl.text = ("✕  %s  OUT" % P["names"][j]) if j >= 0 else ""
			lbl.label_settings.font_color = Color(0.55, 0.55, 0.6)
	# OUT! banner + flash
	var bd := f - banner_f
	if bd >= 0 and bd < 70 and banner_ball >= 0 and f < race_end_f:
		_fit(l_banner, "%s OUT!" % P["names"][banner_ball], 150.0)
		l_banner.label_settings.font_color = col(banner_ball).lightened(0.15)
		l_banner.scale = Vector2.ONE * (1.0 + 0.7 * maxf(0.0, 1.0 - bd / 7.0))
		l_banner.modulate.a = clampf((70 - bd) / 10.0, 0.0, 1.0)
		l_banner2.text = "%d BALLS LEFT" % alive.size()
		l_banner2.modulate.a = l_banner.modulate.a
		flash.color = Color(1, 1, 1, 0.85 * maxf(0.0, 1.0 - bd / 6.0))
	else:
		l_banner.text = ""; l_banner2.text = ""
		flash.color = Color(1, 1, 1, 0)
	# winner + end card
	if f >= race_end_f:
		var w: int = int(P["order"][P["order"].size() - 1])
		var wd := f - race_end_f
		_fit(l_win, "%s JEET GAYA!" % P["names"][w], 110.0)
		l_win.label_settings.font_color = col(w).lightened(0.2)
		l_win.scale = Vector2.ONE * (1.0 + 0.5 * maxf(0.0, 1.0 - wd / 8.0))
		if wd < 6:
			flash.color = Color(1, 1, 1, 0.8 * (1.0 - wd / 6.0))
		var ea := clampf((f - (frames.size() - 60)) / 12.0, 0.0, 1.0)
		end_panel.color.a = 0.55 * ea
		l_cta.modulate.a = ea; sub_pill.modulate.a = ea
		if ea > 0:
			l_win.position.y = lerpf(480.0, 760.0, ea) * U - 110 * U
	else:
		l_win.text = ""
		l_cta.modulate.a = 0; sub_pill.modulate.a = 0
