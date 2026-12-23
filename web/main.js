import * as THREE from "three";

const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/* ---------- Three.js castle: one scroll drives the whole journey ---------- */
function initScene() {
  const canvas = document.getElementById("scene");
  if (!canvas) return;
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
  } catch {
    return; // CSS gradient fallback still reads fine without WebGL
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.75));
  // Recover from GPU context loss instead of freezing on a dead canvas
  renderer.domElement.addEventListener("webglcontextlost", (e) => {
    e.preventDefault();
    setTimeout(() => window.location.reload(), 600);
  });
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.3;

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x070b12);
  scene.fog = new THREE.Fog(0x0a111c, 42, 125);

  const camera = new THREE.PerspectiveCamera(55, 1, 0.1, 220);

  scene.add(new THREE.HemisphereLight(0x8fb4dd, 0x11151c, 1.4));
  const moonLight = new THREE.DirectionalLight(0xaac6e8, 2.6);
  moonLight.position.set(20, 30, 12);
  scene.add(moonLight);
  const warmFill = new THREE.DirectionalLight(0xffd9a3, 0.45);
  warmFill.position.set(-14, 8, 30);
  scene.add(warmFill);

  const mat = (color, opts = {}) => new THREE.MeshStandardMaterial({
    color, roughness: 0.92, metalness: 0.04, ...opts,
  });

  // Procedural canvas textures: coursed stone blocks and the eye banner
  const makeStoneTexture = (rx, ry) => {
    const c = document.createElement("canvas");
    c.width = c.height = 256;
    const g = c.getContext("2d");
    g.fillStyle = "#77879a";
    g.fillRect(0, 0, 256, 256);
    const rows = 6;
    const rh = 256 / rows;
    let seed = 7;
    const rnd = () => {
      seed = (seed * 16807) % 2147483647;
      return seed / 2147483647;
    };
    for (let r = 0; r < rows; r++) {
      let x = -rnd() * 30;
      while (x < 256) {
        const w = 38 + rnd() * 36;
        const v = 100 + Math.floor(rnd() * 46);
        g.fillStyle = `rgb(${v - 6},${v + 8},${v + 22})`;
        g.fillRect(x + 2, r * rh + 2, w - 4, rh - 4);
        x += w;
      }
    }
    g.fillStyle = "rgba(10,16,24,0.55)";
    for (let i = 0; i < 900; i++) {
      g.fillRect(rnd() * 256, rnd() * 256, 2, 2);
    }
    const tex = new THREE.CanvasTexture(c);
    tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
    tex.repeat.set(rx, ry);
    tex.colorSpace = THREE.SRGBColorSpace;
    return tex;
  };

  const makeBannerTexture = () => {
    const c = document.createElement("canvas");
    c.width = 128;
    c.height = 256;
    const g = c.getContext("2d");
    g.fillStyle = "#2f6db3";
    g.fillRect(0, 0, 128, 256);
    g.strokeStyle = "#c7d2dd";
    g.lineWidth = 6;
    g.strokeRect(7, 7, 114, 242);
    g.strokeStyle = "#e8f0f8";
    g.lineWidth = 7;
    g.beginPath();
    g.moveTo(18, 86);
    g.quadraticCurveTo(64, 34, 110, 86);
    g.quadraticCurveTo(64, 132, 18, 86);
    g.closePath();
    g.stroke();
    g.fillStyle = "#e8f0f8";
    g.beginPath();
    g.arc(64, 84, 15, 0, Math.PI * 2);
    g.fill();
    g.fillStyle = "#0a1420";
    g.beginPath();
    g.arc(64, 84, 6.5, 0, Math.PI * 2);
    g.fill();
    g.clearRect(44, 256, 40, 26);
    g.beginPath();
    g.moveTo(44, 242);
    g.lineTo(64, 256);
    g.lineTo(84, 242);
    g.lineTo(84, 256);
    g.lineTo(44, 256);
    g.closePath();
    g.clearRect(40, 240, 48, 16);
    const tex = new THREE.CanvasTexture(c);
    tex.colorSpace = THREE.SRGBColorSpace;
    return tex;
  };

  const stoneTex = makeStoneTexture(5, 1.6);
  const stoneDarkTex = makeStoneTexture(3, 1.4);
  const stoneLightTex = makeStoneTexture(2, 1);
  const keepTex = makeStoneTexture(5, 3);
  const stone = mat(0xb9c8da, { map: stoneTex, bumpMap: stoneTex, bumpScale: 0.7 });
  const stoneDark = mat(0x93a7bd, { map: stoneDarkTex, bumpMap: stoneDarkTex, bumpScale: 0.7 });
  const stoneLight = mat(0xc4d2e2, { map: stoneLightTex, bumpMap: stoneLightTex, bumpScale: 0.6 });
  const keepMat = mat(0xb9c8da, { map: keepTex, bumpMap: keepTex, bumpScale: 0.7 });
  const roofMat = mat(0x3a5a7d);
  const roofDark = mat(0x2d4a68);
  const wood = mat(0x3a2c1e);
  const darkMat = mat(0x0a0f16);
  const bannerMat = mat(0xffffff, {
    map: makeBannerTexture(), transparent: true, alphaTest: 0.45,
    side: THREE.DoubleSide, emissive: 0x24466e, emissiveIntensity: 0.35,
    emissiveMap: null,
  });
  const windowMat = new THREE.MeshBasicMaterial({ color: 0xffc26e, side: THREE.DoubleSide });
  const eyeMat = new THREE.MeshBasicMaterial({ color: 0xa9d4ff });
  const flameMat = new THREE.MeshBasicMaterial({ color: 0xffb454 });

  const castle = new THREE.Group();
  scene.add(castle);
  const banners = [];
  const flames = [];

  const box = (w, h, d, material, x, y, z, parent = castle) => {
    const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), material);
    m.position.set(x, y, z);
    parent.add(m);
    return m;
  };

  /* Ground, courtyard, and the south road */
  const ground = new THREE.Mesh(new THREE.CircleGeometry(70, 48), mat(0x111922));
  ground.rotation.x = -Math.PI / 2;
  castle.add(ground);
  const courtyard = new THREE.Mesh(new THREE.PlaneGeometry(34, 34), mat(0x1b2634));
  courtyard.rotation.x = -Math.PI / 2;
  courtyard.position.y = 0.02;
  castle.add(courtyard);
  const pathMat = mat(0x39485b);
  const road = new THREE.Mesh(new THREE.PlaneGeometry(3.4, 24), pathMat);
  road.rotation.x = -Math.PI / 2;
  road.position.set(0, 0.03, 30);
  castle.add(road);
  const wardPath = new THREE.Mesh(new THREE.PlaneGeometry(3.2, 22), pathMat);
  wardPath.rotation.x = -Math.PI / 2;
  wardPath.position.set(0, 0.035, 7);
  castle.add(wardPath);

  /* Curtain walls (south wall leaves the gate gap) and battlements */
  const wallH = 6;
  const crenels = [];
  const addCrenels = (from, to, fixed, axis) => {
    for (let v = from; v <= to; v += 1.9) {
      crenels.push(axis === "x" ? [v, wallH + 0.35, fixed, 0] : [fixed, wallH + 0.35, v, Math.PI / 2]);
    }
  };
  box(15.5, wallH, 1.6, stone, -10.25, wallH / 2, 18);
  box(15.5, wallH, 1.6, stone, 10.25, wallH / 2, 18);
  box(36, wallH, 1.6, stone, 0, wallH / 2, -18);
  box(1.6, wallH, 36, stone, -18, wallH / 2, 0);
  box(1.6, wallH, 36, stone, 18, wallH / 2, 0);
  addCrenels(-17, -3, 18, "x");
  addCrenels(3, 17, 18, "x");
  addCrenels(-17, 17, -18, "x");
  addCrenels(-17, 17, -18, "z");
  addCrenels(-17, 17, 18, "z");
  const crenelMesh = new THREE.InstancedMesh(
    new THREE.BoxGeometry(0.85, 0.7, 1.7), stoneLight, crenels.length);
  const dummy = new THREE.Object3D();
  crenels.forEach((c, i) => {
    dummy.position.set(c[0], c[1], c[2]);
    dummy.rotation.set(0, c[3], 0);
    dummy.updateMatrix();
    crenelMesh.setMatrixAt(i, dummy.matrix);
  });
  crenelMesh.frustumCulled = false;
  castle.add(crenelMesh);

  /* Corner towers with slate roofs */
  const tower = (x, z) => {
    const g = new THREE.Group();
    g.position.set(x, 0, z);
    const shaft = new THREE.Mesh(new THREE.CylinderGeometry(2.7, 3.1, 10, 28), stone);
    shaft.position.y = 5;
    g.add(shaft);
    const corbel = new THREE.Mesh(new THREE.CylinderGeometry(3.35, 2.95, 0.55, 28), stoneDark);
    corbel.position.y = 9.6;
    g.add(corbel);
    const rim = new THREE.Mesh(new THREE.CylinderGeometry(3.3, 3.1, 0.9, 28), stoneLight);
    rim.position.y = 10.2;
    g.add(rim);
    const slit = new THREE.Mesh(new THREE.BoxGeometry(0.12, 1.15, 0.2), darkMat);
    slit.position.set(x > 0 ? 2.92 : -2.92, 6.8, 0);
    g.add(slit);
    for (let i = 0; i < 10; i++) {
      const a = (i / 10) * Math.PI * 2;
      const cor = new THREE.Mesh(new THREE.BoxGeometry(0.45, 0.5, 0.45), stoneDark);
      cor.position.set(Math.cos(a) * 3.05, 9.35, Math.sin(a) * 3.05);
      cor.rotation.y = -a;
      g.add(cor);
    }
    const roof = new THREE.Mesh(new THREE.ConeGeometry(3.9, 4.4, 28), roofMat);
    roof.position.y = 12.8;
    g.add(roof);
    const finial = new THREE.Mesh(new THREE.SphereGeometry(0.24, 16, 12), eyeMat);
    finial.position.y = 15.2;
    g.add(finial);
    const win = new THREE.Mesh(new THREE.PlaneGeometry(0.45, 0.8), windowMat);
    win.position.set(-x * 0.1, 7, z > 0 ? 2.85 : -2.85);
    if (z < 0) win.rotation.y = Math.PI;
    g.add(win);
    castle.add(g);
  };
  tower(-18, 18); tower(18, 18); tower(-18, -18); tower(18, -18);

  /* Gatehouse: twin turrets, open doors, the watchful eye above the arch */
  const gateTurret = (x) => {
    const t = new THREE.Mesh(new THREE.CylinderGeometry(1.9, 2.1, 8.5, 24), stoneDark);
    t.position.set(x, 4.25, 18);
    castle.add(t);
    const trim = new THREE.Mesh(new THREE.CylinderGeometry(2.35, 2.1, 0.55, 24), stoneLight);
    trim.position.set(x, 8.55, 18);
    castle.add(trim);
    const r = new THREE.Mesh(new THREE.ConeGeometry(2.7, 3.1, 24), roofMat);
    r.position.set(x, 10, 18);
    castle.add(r);
  };
  gateTurret(-3.6); gateTurret(3.6);
  box(9.2, 2.4, 2.6, stoneLight, 0, 7.9, 18);
  box(5.6, 1.3, 2.0, stone, 0, 5.6, 18);
  const gateArch = new THREE.Mesh(new THREE.TorusGeometry(2.75, 0.38, 12, 28, Math.PI), stoneLight);
  gateArch.position.set(0, 4.85, 19.32);
  castle.add(gateArch);
  // Gate doors on hinge pivots at the posts: closed at rest, they swing
  // open as the scroll camera approaches (see placeCamera).
  const mkDoor = (side) => {
    const hinge = new THREE.Group();
    hinge.position.set(side * 3.1, 0, 18.7);
    const slab = new THREE.Mesh(new THREE.BoxGeometry(3.15, 4.8, 0.25), wood);
    slab.position.set(-side * 1.575, 2.4, 0);
    hinge.add(slab);
    [1.0, 2.4, 3.8].forEach((y) => {
      const strap = new THREE.Mesh(new THREE.BoxGeometry(3.15, 0.2, 0.08), darkMat);
      strap.position.set(-side * 1.575, y, 0.17);
      hinge.add(strap);
    });
    const ring = new THREE.Mesh(new THREE.TorusGeometry(0.17, 0.035, 8, 18), darkMat);
    ring.position.set(-side * 2.75, 2.2, 0.22);
    hinge.add(ring);
    castle.add(hinge);
    return hinge;
  };
  const gateDoorL = mkDoor(-1);
  const gateDoorR = mkDoor(1);
  /* The watchful eye on its shield, mounted above the gate */
  const shieldShape = new THREE.Shape();
  shieldShape.moveTo(-1.7, 2.2);
  shieldShape.lineTo(1.7, 2.2);
  shieldShape.quadraticCurveTo(1.74, 0.3, 0, -2.3);
  shieldShape.quadraticCurveTo(-1.74, 0.3, -1.7, 2.2);
  const shieldGroup = new THREE.Group();
  shieldGroup.position.set(0, 8.1, 19.34);
  const shieldBody = new THREE.Mesh(
    new THREE.ExtrudeGeometry(shieldShape, {
      depth: 0.3, bevelEnabled: true, bevelThickness: 0.06,
      bevelSize: 0.06, bevelSegments: 2, curveSegments: 24,
    }),
    mat(0x9db2c8, { metalness: 0.55, roughness: 0.45 })
  );
  shieldGroup.add(shieldBody);
  const shieldField = new THREE.Mesh(
    new THREE.ShapeGeometry(shieldShape, 24),
    mat(0x2d4a68, { roughness: 0.7 })
  );
  shieldField.scale.setScalar(0.8);
  shieldField.position.z = 0.38;
  shieldGroup.add(shieldField);
  // Almond eye: dark liner, white, iris, pupil, glint (layered front to back)
  const eyeShape = new THREE.Shape();
  eyeShape.moveTo(-0.98, 0);
  eyeShape.quadraticCurveTo(0, 0.66, 0.98, 0);
  eyeShape.quadraticCurveTo(0, -0.66, -0.98, 0);
  const eyeLiner = new THREE.Mesh(new THREE.ShapeGeometry(eyeShape, 24), darkMat);
  eyeLiner.scale.setScalar(1.1);
  eyeLiner.position.set(0, 0.62, 0.39);
  shieldGroup.add(eyeLiner);
  const eyeWhite = new THREE.Mesh(
    new THREE.ShapeGeometry(eyeShape, 24),
    mat(0xe8f0f8, { roughness: 0.35 })
  );
  eyeWhite.position.set(0, 0.62, 0.41);
  shieldGroup.add(eyeWhite);
  const iris = new THREE.Mesh(
    new THREE.CircleGeometry(0.31, 28),
    new THREE.MeshBasicMaterial({ color: 0x6ea8e8 })
  );
  iris.position.set(0, 0.62, 0.43);
  shieldGroup.add(iris);
  const pupil = new THREE.Mesh(
    new THREE.CircleGeometry(0.15, 24),
    new THREE.MeshBasicMaterial({ color: 0x070b12 })
  );
  pupil.position.set(0, 0.62, 0.45);
  shieldGroup.add(pupil);
  const glint = new THREE.Mesh(
    new THREE.CircleGeometry(0.055, 12),
    new THREE.MeshBasicMaterial({ color: 0xffffff })
  );
  glint.position.set(0.08, 0.71, 0.47);
  shieldGroup.add(glint);
  castle.add(shieldGroup);
  [-2.9, 2.9].forEach((x) => {
    const b = new THREE.Mesh(new THREE.PlaneGeometry(1.1, 2.7), bannerMat);
    b.position.set(x, 5.1, 19.3);
    castle.add(b);
    banners.push(b);
    const stand = new THREE.Mesh(new THREE.CylinderGeometry(0.07, 0.09, 1.1, 6), darkMat);
    stand.position.set(x, 6.6, 19.3);
    castle.add(stand);
    const flame = new THREE.Mesh(new THREE.ConeGeometry(0.13, 0.42, 10), flameMat);
    flame.position.set(x, 7.35, 19.3);
    castle.add(flame);
    flames.push(flame);
  });
  const gateLight = new THREE.PointLight(0xffa64d, 24, 24, 2);
  gateLight.position.set(0, 5.4, 21);
  castle.add(gateLight);
  // Torch sconces along the south wall face
  [-13, -8, 8, 13].forEach((x) => {
    const sconce = new THREE.Mesh(new THREE.CylinderGeometry(0.05, 0.07, 0.7, 8), darkMat);
    sconce.position.set(x, 4.3, 19.0);
    castle.add(sconce);
    const fl = new THREE.Mesh(new THREE.ConeGeometry(0.14, 0.45, 10), flameMat);
    fl.position.set(x, 4.85, 19.0);
    castle.add(fl);
    flames.push(fl);
  });

  /* Great hall (east) and armory (west): hollow shells the camera
     journey enters, with dressed interiors */
  const hall = (x, s, great) => {
    const g = new THREE.Group();
    g.position.set(x, 0, -2);
    g.scale.setScalar(s);
    const addBox = (w, h, d, m, px, py, pz, ry = 0) => {
      const b = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), m);
      b.position.set(px, py, pz);
      b.rotation.y = ry;
      g.add(b);
      return b;
    };
    const addFlame = (px, py, pz, r = 0.14, h = 0.45) => {
      const f = new THREE.Mesh(new THREE.ConeGeometry(r, h, 10), flameMat);
      f.position.set(px, py, pz);
      g.add(f);
      flames.push(f);
      return f;
    };
    // Floor and walls (door gaps 2.8 wide, 3.0 tall, north and south)
    addBox(7.4, 0.3, 11.4, stoneDark, 0, 0.15, 0);
    addBox(0.35, 4.5, 11, stoneDark, -3.32, 2.25, 0);
    addBox(0.35, 4.5, 11, stoneDark, 3.32, 2.25, 0);
    [-5.32, 5.32].forEach((z) => {
      addBox(2.1, 4.5, 0.35, stoneDark, -2.45, 2.25, z);
      addBox(2.1, 4.5, 0.35, stoneDark, 2.45, 2.25, z);
      addBox(2.8, 1.5, 0.35, stoneDark, 0, 3.75, z);
    });
    [[-3.32, -5.32], [3.32, -5.32], [-3.32, 5.32], [3.32, 5.32]].forEach(([cx, cz]) => {
      addBox(0.55, 4.5, 0.55, stoneLight, cx, 2.25, cz);
    });
    // Roof beams across the interior
    [-4, -1.4, 1.4, 4].forEach((z) => addBox(7, 0.28, 0.35, wood, 0, 4.4, z));
    addBox(0.35, 0.3, 11, wood, 0, 4.55, 0);
    const roof = new THREE.Mesh(new THREE.ConeGeometry(5.4, 3.2, 4), roofMat);
    roof.rotation.y = Math.PI / 4;
    roof.scale.set(1, 1, 1.5);
    roof.position.y = 6.1;
    g.add(roof);
    for (let i = 0; i < 3; i++) {
      const win = new THREE.Mesh(new THREE.PlaneGeometry(0.7, 1.1), windowMat);
      win.position.set(x > 0 ? -3.55 : 3.55, 2.6, -3.2 + i * 3.2);
      win.rotation.y = x > 0 ? -Math.PI / 2 : Math.PI / 2;
      g.add(win);
    }
    const steel = mat(0xb9c8da, { metalness: 0.7, roughness: 0.35 });
    if (great) {
      /* Great hall interior: long table, benches, hearth, chandelier */
      addBox(2.8, 0.06, 7.4, mat(0x5a2430), -0.4, 0.34, 0);
      addBox(1.7, 0.14, 6.6, wood, 0, 1.06, 0);
      [-0.7, 0.7].forEach((lx) => [-2.9, 2.9].forEach((lz) =>
        addBox(0.16, 1.06, 0.16, wood, lx, 0.53, lz)));
      [-1.25, 1.25].forEach((bx) => {
        addBox(0.45, 0.12, 6.6, wood, bx, 0.62, 0);
        [-2.9, 2.9].forEach((lz) => addBox(0.4, 0.62, 0.18, wood, bx, 0.31, lz));
      });
      [[0, 3.9], [0, -3.9]].forEach(([sx, sz]) => {
        const stool = new THREE.Mesh(new THREE.CylinderGeometry(0.34, 0.4, 0.55, 14), wood);
        stool.position.set(sx, 0.58, sz);
        g.add(stool);
      });
      [[-2.5, -3.4], [2.5, -3.4], [-2.5, 3.4], [2.5, 3.4]].forEach(([cx, cz]) => {
        const col = new THREE.Mesh(new THREE.CylinderGeometry(0.3, 0.34, 4.5, 20), stoneLight);
        col.position.set(cx, 2.25, cz);
        g.add(col);
      });
      // Hearth on the east wall, north end
      addBox(1.0, 2.6, 2.6, stoneDark, 2.95, 1.3, -4.4);
      addBox(0.2, 1.1, 1.3, darkMat, 2.42, 0.85, -4.4);
      addBox(1.15, 0.18, 2.9, stoneLight, 2.9, 2.65, -4.4);
      [-0.35, 0, 0.35].forEach((dz) => {
        const log = new THREE.Mesh(new THREE.CylinderGeometry(0.09, 0.09, 1.1, 8), wood);
        log.rotation.x = Math.PI / 2;
        log.position.set(2.3, 0.45, -4.4 + dz);
        g.add(log);
      });
      addFlame(2.3, 1.0, -4.75, 0.24, 0.75);
      addFlame(2.3, 1.1, -4.4, 0.3, 0.95);
      addFlame(2.3, 1.0, -4.05, 0.24, 0.75);
      const hearthLight = new THREE.PointLight(0xff8c3b, 34, 15, 2);
      hearthLight.position.set(1.9, 1.7, -4.4);
      g.add(hearthLight);
      // Chandelier over the table
      const ring = new THREE.Mesh(new THREE.TorusGeometry(0.95, 0.07, 10, 28), darkMat);
      ring.rotation.x = Math.PI / 2;
      ring.position.set(0, 3.5, 0);
      g.add(ring);
      const chain = new THREE.Mesh(new THREE.CylinderGeometry(0.03, 0.03, 1.0, 6), darkMat);
      chain.position.set(0, 4.05, 0);
      g.add(chain);
      for (let i = 0; i < 6; i++) {
        const a = (i / 6) * Math.PI * 2;
        addFlame(Math.cos(a) * 0.95, 3.72, Math.sin(a) * 0.95, 0.07, 0.3);
      }
      const hallLight = new THREE.PointLight(0xffc98a, 20, 13, 2);
      hallLight.position.set(0, 3.1, 0);
      g.add(hallLight);
      // Watcher shields on the west wall
      [-2.2, 2.2].forEach((z) => {
        const sg = new THREE.Group();
        sg.position.set(-3.08, 2.9, z);
        sg.rotation.y = Math.PI / 2;
        const sm = new THREE.Mesh(new THREE.ShapeGeometry(shieldShape, 16), steel);
        sm.scale.setScalar(0.42);
        sg.add(sm);
        const em = new THREE.Mesh(new THREE.ShapeGeometry(eyeShape, 16), eyeMat);
        em.scale.setScalar(0.3);
        em.position.set(0, 0.26, 0.02);
        sg.add(em);
        g.add(sg);
      });
    } else {
      /* Armory interior: sword racks, armor stand, shield stack, bench */
      const mkRack = (px, pz, ry) => {
        const rg = new THREE.Group();
        rg.position.set(px, 0.3, pz);
        rg.rotation.y = ry;
        [-0.95, 0.95].forEach((lx) => {
          const post = new THREE.Mesh(new THREE.BoxGeometry(0.12, 2.2, 0.12), wood);
          post.position.set(lx, 1.1, 0);
          rg.add(post);
        });
        [0.6, 1.5].forEach((ly) => {
          const bar = new THREE.Mesh(new THREE.BoxGeometry(2.0, 0.1, 0.08), wood);
          bar.position.set(0, ly, 0.06);
          rg.add(bar);
        });
        for (let i = 0; i < 4; i++) {
          const sword = new THREE.Group();
          sword.position.set(-0.66 + i * 0.44, 0.55, 0.12);
          sword.rotation.z = 0.1;
          const blade = new THREE.Mesh(new THREE.BoxGeometry(0.09, 1.15, 0.03), steel);
          blade.position.y = 0.58;
          sword.add(blade);
          const guard = new THREE.Mesh(new THREE.BoxGeometry(0.24, 0.06, 0.06), darkMat);
          guard.position.y = 1.14;
          sword.add(guard);
          const grip = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.26, 0.05), darkMat);
          grip.position.y = 1.28;
          sword.add(grip);
          rg.add(sword);
        }
        g.add(rg);
      };
      mkRack(-2.85, 0, Math.PI / 2);
      mkRack(2.85, 0, -Math.PI / 2);
      mkRack(0, -4.9, 0);
      // Armor stand
      const standBase = new THREE.Mesh(new THREE.CylinderGeometry(0.45, 0.52, 0.12, 16), darkMat);
      standBase.position.set(1.7, 0.36, 2.2);
      g.add(standBase);
      const standPole = new THREE.Mesh(new THREE.CylinderGeometry(0.05, 0.05, 1.0, 8), darkMat);
      standPole.position.set(1.7, 0.9, 2.2);
      g.add(standPole);
      const cuirass = new THREE.Mesh(new THREE.CapsuleGeometry(0.34, 0.8, 5, 14), steel);
      cuirass.position.set(1.7, 1.75, 2.2);
      g.add(cuirass);
      const helm = new THREE.Mesh(new THREE.SphereGeometry(0.3, 16, 12), steel);
      helm.position.set(1.7, 2.55, 2.2);
      g.add(helm);
      const plume = new THREE.Mesh(new THREE.BoxGeometry(0.08, 0.5, 0.34), mat(0x8c2f39));
      plume.position.set(1.7, 2.92, 2.2);
      plume.rotation.x = 0.3;
      g.add(plume);
      // Shield stack leaning on the south wall
      [-1.8, -0.7, 0.4].forEach((sx) => {
        const sh = new THREE.Mesh(new THREE.ShapeGeometry(shieldShape, 16), steel);
        sh.scale.setScalar(0.55);
        sh.position.set(sx, 1.35, 4.85);
        sh.rotation.set(-0.22, Math.PI, 0);
        g.add(sh);
      });
      // Workbench, barrel, crate
      addBox(2.4, 0.12, 0.9, wood, -1.6, 1.1, -4.6);
      [-2.6, -0.6].forEach((lx) => addBox(0.14, 0.8, 0.8, wood, lx, 0.7, -4.6));
      const innerBarrel = new THREE.Mesh(new THREE.CylinderGeometry(0.42, 0.42, 1.05, 14), wood);
      innerBarrel.position.set(2.4, 0.83, 3.8);
      g.add(innerBarrel);
      addBox(0.95, 0.95, 0.95, mat(0x6b5636), -2.2, 0.78, 3.6, 0.4);
      // Torch light
      const armLight = new THREE.PointLight(0xffa64d, 32, 13, 2);
      armLight.position.set(0, 3.3, 0);
      g.add(armLight);
      addFlame(-3.05, 2.7, -2.5, 0.13, 0.42);
      addFlame(3.05, 2.7, 2.5, 0.13, 0.42);
    }
    castle.add(g);
  };
  hall(11.5, 1, true);
  hall(-11.5, 0.82, false);

  /* The keep: great tower at the north end, door at ground level */
  const keep = new THREE.Group();
  keep.position.set(0, 0, -10);
  castle.add(keep);
  const keepShaft = new THREE.Mesh(new THREE.CylinderGeometry(6.5, 7, 17, 36), keepMat);
  keepShaft.position.y = 8.5;
  keep.add(keepShaft);
  const keepCorbel = new THREE.Mesh(new THREE.CylinderGeometry(7.35, 6.75, 0.7, 36), stoneDark);
  keepCorbel.position.y = 16.55;
  keep.add(keepCorbel);
  const keepRim = new THREE.Mesh(new THREE.CylinderGeometry(7.2, 7.2, 0.9, 36), stoneLight);
  keepRim.position.y = 17.2;
  keep.add(keepRim);
  const keepRoof = new THREE.Mesh(new THREE.ConeGeometry(7.8, 5.6, 36), roofDark);
  keepRoof.position.y = 20.4;
  keep.add(keepRoof);
  const keepFinial = new THREE.Mesh(new THREE.SphereGeometry(0.34, 18, 14), eyeMat);
  for (let i = 0; i < 10; i++) {
    const a = (i / 10) * Math.PI * 2 + 0.3;
    const slit = new THREE.Mesh(new THREE.BoxGeometry(0.2, 1.3, 0.14), darkMat);
    slit.position.set(Math.sin(a) * 6.78, 12.2, Math.cos(a) * 6.78);
    slit.rotation.y = a;
    keep.add(slit);
  }
  keepFinial.position.y = 23.4;
  keep.add(keepFinial);
  for (let i = 0; i < 14; i++) {
    const a = (i / 14) * Math.PI * 2;
    const m = box(0.8, 0.8, 1.6, stoneLight, Math.sin(a) * 6.9, 17.9, Math.cos(a) * 6.9, keep);
    m.rotation.y = a;
  }
  // lit windows spiralling the south face
  [-0.55, -0.28, 0, 0.28, 0.55].forEach((a, i) => {
    [6.5, 10, 13.5].forEach((y) => {
      const win = new THREE.Mesh(new THREE.PlaneGeometry(0.55, 0.95), windowMat);
      win.position.set(Math.sin(a) * 6.62, y + (i % 2) * 0.6, Math.cos(a) * 6.62);
      win.rotation.y = a;
      keep.add(win);
    });
  });
  const keepDoor = new THREE.Mesh(new THREE.PlaneGeometry(2.2, 3.6), darkMat);
  keepDoor.position.set(0, 1.8, 6.62);
  keep.add(keepDoor);
  const doorEye = new THREE.Mesh(new THREE.CircleGeometry(0.55, 24), eyeMat);
  doorEye.position.set(0, 4.4, 6.66);
  keep.add(doorEye);
  const doorPupil = new THREE.Mesh(new THREE.CircleGeometry(0.22, 20), darkMat);
  doorPupil.position.set(0, 4.4, 6.68);
  keep.add(doorPupil);
  // Door steps, arch stones and braziers
  [[3.0, 0.5, 7.25], [3.5, 0.32, 8.05], [4.0, 0.16, 8.85]].forEach(([w, h, z]) => {
    const step = new THREE.Mesh(new THREE.BoxGeometry(w, h, 0.85), stoneLight);
    step.position.set(0, h / 2, z);
    keep.add(step);
  });
  const doorArch = new THREE.Mesh(new THREE.TorusGeometry(1.55, 0.3, 12, 24, Math.PI), stoneLight);
  doorArch.position.set(0, 3.6, 6.66);
  keep.add(doorArch);
  [-2.3, 2.3].forEach((x) => {
    const bowl = new THREE.Mesh(new THREE.CylinderGeometry(0.42, 0.24, 0.35, 16), darkMat);
    bowl.position.set(x, 1.05, 7.4);
    keep.add(bowl);
    const stem = new THREE.Mesh(new THREE.CylinderGeometry(0.07, 0.1, 0.9, 8), darkMat);
    stem.position.set(x, 0.5, 7.4);
    keep.add(stem);
    const fl = new THREE.Mesh(new THREE.ConeGeometry(0.22, 0.62, 12), flameMat);
    fl.position.set(x, 1.55, 7.4);
    keep.add(fl);
    flames.push(fl);
  });

  /* Courtyard dressing: barrels with iron bands, crates, scattered rocks */
  const propAnchors = [
    [9.3, -5], [9.6, 1.5], [-9.2, -5], [-9.4, 1],
    [4.9, -4.4], [-4.9, -4.4], [6.8, 13.5], [-6.8, 13.5], [8.8, 6], [-8.8, 6],
  ];
  const barrelMesh = new THREE.InstancedMesh(
    new THREE.CylinderGeometry(0.42, 0.42, 1.05, 14), wood, propAnchors.length);
  const bandMesh = new THREE.InstancedMesh(
    new THREE.TorusGeometry(0.44, 0.045, 8, 20), darkMat, propAnchors.length * 2);
  const crateMesh = new THREE.InstancedMesh(
    new THREE.BoxGeometry(0.95, 0.95, 0.95), mat(0x6b5636), 12);
  propAnchors.forEach((a, i) => {
    const x = a[0] + (Math.random() - 0.5) * 1.2;
    const z = a[1] + (Math.random() - 0.5) * 1.2;
    dummy.position.set(x, 0.53, z);
    dummy.rotation.set(0, Math.random() * 3, 0);
    dummy.scale.setScalar(1);
    dummy.updateMatrix();
    barrelMesh.setMatrixAt(i, dummy.matrix);
    [0.25, 0.8].forEach((y, k) => {
      dummy.position.set(x, y, z);
      dummy.rotation.set(Math.PI / 2, 0, 0);
      dummy.updateMatrix();
      bandMesh.setMatrixAt(i * 2 + k, dummy.matrix);
    });
  });
  for (let i = 0; i < 12; i++) {
    const a = propAnchors[i % propAnchors.length];
    dummy.position.set(
      a[0] + (Math.random() - 0.5) * 2.4, 0.48, a[1] + (Math.random() - 0.5) * 2.4);
    dummy.rotation.set(0, Math.random() * 3, 0);
    dummy.scale.setScalar(0.8 + Math.random() * 0.5);
    dummy.updateMatrix();
    crateMesh.setMatrixAt(i, dummy.matrix);
  }
  const rockMesh = new THREE.InstancedMesh(
    new THREE.IcosahedronGeometry(1, 1), mat(0x5d6d80, { roughness: 0.95 }), 90);
  for (let i = 0; i < 90; i++) {
    let x = (Math.random() - 0.5) * 110;
    const z = -30 + Math.random() * 95;
    if (Math.abs(x) < 7 && z > 10) x += x < 0 ? -8 : 8;
    if (Math.abs(x) < 24 && Math.abs(z) < 24) x += x < 0 ? -20 : 20;
    const s = 0.35 + Math.random() * 1.5;
    dummy.position.set(x, s * 0.3, z);
    dummy.rotation.set(Math.random() * 3, Math.random() * 3, Math.random() * 3);
    dummy.scale.set(s, s * 0.65, s);
    dummy.updateMatrix();
    rockMesh.setMatrixAt(i, dummy.matrix);
  }
  dummy.scale.setScalar(1);
  dummy.rotation.set(0, 0, 0);
  barrelMesh.frustumCulled = false;
  bandMesh.frustumCulled = false;
  crateMesh.frustumCulled = false;
  rockMesh.frustumCulled = false;
  castle.add(barrelMesh, bandMesh, crateMesh, rockMesh);
  const roadStoneMesh = new THREE.InstancedMesh(
    new THREE.IcosahedronGeometry(0.32, 1), stoneLight, 30);
  for (let i = 0; i < 30; i++) {
    const side = i % 2 === 0 ? -1 : 1;
    const z = 20 + (i >> 1) * 2.1 + (Math.random() - 0.5) * 0.7;
    dummy.position.set(side * (4.3 + Math.random() * 0.5), 0.12, z);
    dummy.rotation.set(Math.random() * 3, Math.random() * 3, 0);
    dummy.scale.setScalar(0.8 + Math.random() * 0.7);
    dummy.updateMatrix();
    roadStoneMesh.setMatrixAt(i, dummy.matrix);
  }
  const grassMesh = new THREE.InstancedMesh(
    new THREE.ConeGeometry(0.16, 0.5, 6), mat(0x2a4234), 260);
  for (let i = 0; i < 260; i++) {
    let x = (Math.random() - 0.5) * 64;
    const z = 18 + Math.random() * 36;
    if (Math.abs(x) < 5.2) x += x < 0 ? -5.5 : 5.5;
    const s = 0.7 + Math.random() * 0.9;
    dummy.position.set(x, 0.2 * s, z);
    dummy.rotation.set((Math.random() - 0.5) * 0.4, Math.random() * 3, (Math.random() - 0.5) * 0.4);
    dummy.scale.setScalar(s);
    dummy.updateMatrix();
    grassMesh.setMatrixAt(i, dummy.matrix);
  }
  dummy.scale.setScalar(1);
  dummy.rotation.set(0, 0, 0);
  roadStoneMesh.frustumCulled = false;
  grassMesh.frustumCulled = false;
  castle.add(roadStoneMesh, grassMesh);

  /* Exterior spiral stair winding up the keep to the parapet */
  const STAIR_TURNS = Math.PI * 4.5;
  const stepCount = 84;
  const stepMesh = new THREE.InstancedMesh(
    new THREE.BoxGeometry(1.7, 0.18, 1.8), stoneLight, stepCount);
  for (let i = 0; i < stepCount; i++) {
    const f = i / (stepCount - 1);
    const a = f * STAIR_TURNS;
    dummy.position.set(Math.sin(a) * 7.5, 0.35 + f * 17.1, -10 + Math.cos(a) * 7.5);
    dummy.rotation.set(0, a, 0);
    dummy.scale.setScalar(1);
    dummy.updateMatrix();
    stepMesh.setMatrixAt(i, dummy.matrix);
  }
  stepMesh.frustumCulled = false;
  castle.add(stepMesh);
  const railPts = [];
  for (let k = 0; k <= 100; k++) {
    const f = k / 100;
    const a = f * STAIR_TURNS;
    railPts.push(new THREE.Vector3(
      Math.sin(a) * 8.35, 1.45 + f * 17.1, -10 + Math.cos(a) * 8.35));
  }
  const rail = new THREE.Mesh(
    new THREE.TubeGeometry(new THREE.CatmullRomCurve3(railPts), 160, 0.07, 6),
    mat(0x2a3442, { metalness: 0.6, roughness: 0.45 }));
  castle.add(rail);

  /* The horde: AI attackers massing on the south field, surging at the gate */
  const HORDE = 90;
  const hordeBodyGeo = new THREE.CapsuleGeometry(0.34, 0.75, 6, 14);
  hordeBodyGeo.translate(0, 0.78, 0);
  const hordeBody = new THREE.InstancedMesh(hordeBodyGeo, mat(0x5a2c3c), HORDE);
  const hordeHead = new THREE.InstancedMesh(
    new THREE.SphereGeometry(0.26, 18, 14), mat(0x67333f), HORDE);
  const hordeVisor = new THREE.InstancedMesh(
    new THREE.BoxGeometry(0.5, 0.11, 0.08),
    new THREE.MeshBasicMaterial({ color: 0xff3b30 }), HORDE);
  hordeBody.frustumCulled = false;
  hordeHead.frustumCulled = false;
  hordeVisor.frustumCulled = false;
  const spearGeo = new THREE.CylinderGeometry(0.03, 0.045, 2.7, 8);
  spearGeo.translate(0, 1.15, 0);
  const hordeSpear = new THREE.InstancedMesh(
    spearGeo, mat(0x4a3826), Math.ceil(HORDE / 3));
  hordeSpear.frustumCulled = false;
  castle.add(hordeSpear);
  castle.add(hordeBody, hordeHead, hordeVisor);
  const hordeField = new THREE.Mesh(new THREE.PlaneGeometry(76, 44), mat(0x1a2432));
  hordeField.rotation.x = -Math.PI / 2;
  hordeField.position.set(0, 0.015, 40);
  castle.add(hordeField);

  /* Cyberspace spawn rain: glyph columns fall over the horde field and
     attackers materialize out of it at the far band (see updateHorde). */
  const glyphCanvas = document.createElement("canvas");
  glyphCanvas.width = glyphCanvas.height = 512;
  const gly = glyphCanvas.getContext("2d");
  gly.font = "bold 40px monospace";
  gly.textAlign = "center";
  gly.textBaseline = "middle";
  const glyphs = "01<>/\\|{}[]#$%&@*+=;:XYZ8273アイウエカキクケサシスセソ";
  gly.fillStyle = "#baffd0";
  for (let r = 0; r < 8; r++) {
    for (let cI = 0; cI < 8; cI++) {
      gly.fillText(glyphs[(Math.random() * glyphs.length) | 0], cI * 64 + 32, r * 64 + 34);
    }
  }
  const glyphTex = new THREE.CanvasTexture(glyphCanvas);
  const RAIN = 1500;
  const rainPos = new Float32Array(RAIN * 3);
  const rainSeed = new Float32Array(RAIN);
  const rainData = [];
  for (let i = 0; i < RAIN; i++) {
    let x = (Math.random() - 0.5) * 54;
    if (Math.abs(x) < 4.6) x += x < 0 ? -5 : 5;
    const z = 42 + Math.random() * 10;
    const y = Math.random() * 15;
    rainData.push({ x, z, y, speed: 2.6 + Math.random() * 4.5 });
    rainPos.set([x, y, z], i * 3);
    rainSeed[i] = Math.random() * 64;
  }
  const rainGeo = new THREE.BufferGeometry();
  rainGeo.setAttribute("position", new THREE.BufferAttribute(rainPos, 3));
  rainGeo.setAttribute("aSeed", new THREE.BufferAttribute(rainSeed, 1));
  const rainMat = new THREE.ShaderMaterial({
    uniforms: { uTex: { value: glyphTex }, uFactor: { value: 800 } },
    transparent: true,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    vertexShader: `
      attribute float aSeed;
      varying float vSeed;
      varying float vY;
      uniform float uFactor;
      void main() {
        vSeed = aSeed;
        vY = position.y;
        vec4 mv = modelViewMatrix * vec4(position, 1.0);
        gl_PointSize = clamp(0.34 * uFactor / -mv.z, 2.0, 42.0);
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: `
      uniform sampler2D uTex;
      varying float vSeed;
      varying float vY;
      void main() {
        float col = mod(vSeed, 8.0);
        float row = floor(mod(vSeed, 64.0) / 8.0);
        vec2 uv = (gl_PointCoord + vec2(col, row)) / 8.0;
        uv.y = 1.0 - uv.y;
        float a = texture2D(uTex, uv).a;
        float fade = smoothstep(0.0, 2.2, vY) * (1.0 - smoothstep(10.0, 15.0, vY));
        vec3 col3 = mix(vec3(0.05, 0.5, 0.18), vec3(0.45, 1.0, 0.6), smoothstep(0.0, 7.0, vY));
        gl_FragColor = vec4(col3, a * fade * 0.85);
      }`,
  });
  const rain = new THREE.Points(rainGeo, rainMat);
  rain.frustumCulled = false;
  castle.add(rain);

  /* The portal: a wall of falling cyberspace glyphs on the far horizon
     the horde pours out of. Animated in the fragment shader. */
  const portalMat = new THREE.ShaderMaterial({
    uniforms: { uTex: { value: glyphTex }, uTime: { value: 0 } },
    transparent: true,
    depthWrite: false,
    vertexShader: `
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }`,
    fragmentShader: `
      uniform sampler2D uTex;
      uniform float uTime;
      varying vec2 vUv;
      float hash(vec2 p) {
        return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
      }
      void main() {
        vec2 grid = vec2(64.0, 18.0);
        vec2 cell = floor(vUv * grid);
        vec2 f = fract(vUv * grid);
        float colHash = hash(vec2(cell.x, 3.7));
        float rowFromTop = grid.y - 1.0 - cell.y;
        float bright = 0.0;
        for (int k = 0; k < 2; k++) {
          float off = float(k) * 0.53;
          float speed = 0.22 + colHash * 0.3;
          float head = fract(uTime * speed + colHash * 7.0 + off) * 21.0;
          float dist = head - rowFromTop;
          if (dist > 0.0) bright = max(bright, exp(-dist * 0.5));
          bright = max(bright, 1.0 - smoothstep(0.0, 1.8, abs(dist)));
        }
        float stepT = floor(uTime * 9.0 + cell.y * 1.7 + colHash * 31.0);
        float ci = hash(vec2(cell.x * 3.1, stepT * 7.7));
        float idx = floor(ci * 64.0);
        vec2 atlasCell = vec2(mod(idx, 8.0), floor(idx / 8.0));
        vec2 auv = (atlasCell + vec2(f.x, 1.0 - f.y)) / 8.0;
        float glyph = texture2D(uTex, auv).a;
        vec3 col3 = mix(vec3(0.02, 0.14, 0.05), vec3(0.35, 1.0, 0.5), bright);
        float edge = smoothstep(0.0, 0.07, vUv.x) * (1.0 - smoothstep(0.93, 1.0, vUv.x))
          * smoothstep(0.0, 0.12, vUv.y) * (1.0 - smoothstep(0.88, 1.0, vUv.y));
        float a = (0.5 + glyph * bright * 0.9) * edge;
        gl_FragColor = vec4(col3 * (0.3 + glyph * bright), a);
      }`,
  });
  const portal = new THREE.Mesh(new THREE.PlaneGeometry(70, 18), portalMat);
  portal.position.set(0, 8.4, 55);
  portal.rotation.y = Math.PI;
  castle.add(portal);
  // Broken pillars flanking the portal mouth
  [-10, 10].forEach((x) => {
    const pillar = new THREE.Mesh(new THREE.CylinderGeometry(0.9, 1.1, 7, 20), stoneDark);
    pillar.position.set(x, 3.5, 52);
    castle.add(pillar);
    const capital = new THREE.Mesh(new THREE.BoxGeometry(2.3, 0.6, 2.3), stoneLight);
    capital.position.set(x, 7.3, 52);
    castle.add(capital);
    const fallen = new THREE.Mesh(new THREE.CylinderGeometry(0.85, 0.95, 4.2, 20), stoneDark);
    fallen.rotation.set(0, x > 0 ? 0.5 : -0.4, Math.PI / 2);
    fallen.position.set(x * 1.5, 0.95, 50.5);
    castle.add(fallen);
  });
  const horde = [];
  {
    let s = 99;
    const rnd = () => {
      s = (s * 16807) % 2147483647;
      return s / 2147483647;
    };
    for (let i = 0; i < HORDE; i++) {
      let x = (rnd() - 0.5) * 56;
      if (Math.abs(x) < 5) x += x < 0 ? -5.5 : 5.5;
      const z0 = rnd() * 34;
      const speed = 0.55 + rnd() * 0.85;
      horde.push({
        x, z0, speed, spawn: (z0 / speed) * 0.8,
        scale: 1.25 + rnd() * 0.45, phase: rnd() * Math.PI * 2,
      });
    }
  }
  // crimson standards planted in the horde
  [[-14, 30], [-6, 38], [5, 34], [13, 29], [0, 44]].forEach((p) => {
    const pole = new THREE.Mesh(new THREE.CylinderGeometry(0.06, 0.08, 3.6, 6), wood);
    pole.position.set(p[0], 1.8, p[1]);
    castle.add(pole);
    const geo = new THREE.PlaneGeometry(1.15, 2.1);
    geo.translate(0.58, -1.05, 0);
    const flag = new THREE.Mesh(geo, mat(0x9c1f2e, {
      side: THREE.DoubleSide, emissive: 0x3a0a12, emissiveIntensity: 0.6,
    }));
    flag.position.set(p[0], 3.5, p[1]);
    castle.add(flag);
    banners.push(flag);
  });

  /* Stars and moon */
  const starPts = [];
  for (let i = 0; i < 700; i++) {
    const a = Math.random() * Math.PI * 2;
    const e = Math.random() * 0.9 + 0.15;
    const r = 95;
    starPts.push(Math.cos(a) * Math.cos(e) * r, Math.sin(e) * r, Math.sin(a) * Math.cos(e) * r);
  }
  const starGeo = new THREE.BufferGeometry();
  starGeo.setAttribute("position", new THREE.Float32BufferAttribute(starPts, 3));
  const stars = new THREE.Points(starGeo, new THREE.PointsMaterial({
    color: 0xbdd5ee, size: 0.35, transparent: true, opacity: 0.85,
    depthWrite: false, fog: false,
  }));
  scene.add(stars);
  const moon = new THREE.Mesh(
    new THREE.CircleGeometry(4, 32),
    new THREE.MeshBasicMaterial({ color: 0xdcebf8, fog: false }));
  moon.position.set(38, 34, -78);
  moon.lookAt(0, 4, 0);
  scene.add(moon);
  const glowCanvas = document.createElement("canvas");
  glowCanvas.width = glowCanvas.height = 128;
  const gg = glowCanvas.getContext("2d");
  const grad = gg.createRadialGradient(64, 64, 2, 64, 64, 64);
  grad.addColorStop(0, "rgba(220,235,250,0.8)");
  grad.addColorStop(0.35, "rgba(170,200,235,0.25)");
  grad.addColorStop(1, "rgba(170,200,235,0)");
  gg.fillStyle = grad;
  gg.fillRect(0, 0, 128, 128);
  const moonGlow = new THREE.Sprite(new THREE.SpriteMaterial({
    map: new THREE.CanvasTexture(glowCanvas), transparent: true,
    depthWrite: false, fog: false,
  }));
  moonGlow.scale.setScalar(36);
  moonGlow.position.copy(moon.position);
  scene.add(moonGlow);

  /* Gradient night sky dome */
  const sky = new THREE.Mesh(
    new THREE.SphereGeometry(185, 24, 14),
    new THREE.ShaderMaterial({
      side: THREE.BackSide,
      depthWrite: false,
      uniforms: {
        top: { value: new THREE.Color(0x1a2c47) },
        horizon: { value: new THREE.Color(0x0d1624) },
        bottom: { value: new THREE.Color(0x05080e) },
      },
      vertexShader: `
        varying vec3 vP;
        void main() {
          vP = position;
          gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
        }`,
      fragmentShader: `
        varying vec3 vP;
        uniform vec3 top;
        uniform vec3 horizon;
        uniform vec3 bottom;
        void main() {
          float h = normalize(vP).y;
          vec3 col = h > 0.0
            ? mix(horizon, top, pow(h, 0.55))
            : mix(horizon, bottom, pow(-h, 0.6));
          gl_FragColor = vec4(col, 1.0);
        }`,
    }));
  scene.add(sky);

  /* Hills and pines ring the castle; south road stays clear */
  [[-58, -42, 27, 7], [56, -54, 31, 8], [0, -80, 38, 10], [-72, 16, 25, 6],
   [70, 24, 27, 6], [-42, 62, 24, 5], [48, 64, 26, 5]].forEach((h) => {
    const m = new THREE.Mesh(new THREE.SphereGeometry(1, 32, 20), mat(0x101a28));
    m.scale.set(h[2], h[3], h[2] * 0.55);
    m.position.set(h[0], -h[3] * 0.3, h[1]);
    castle.add(m);
  });
  const treeRand = (() => {
    let s = 1234;
    return () => {
      s = (s * 16807) % 2147483647;
      return s / 2147483647;
    };
  })();
  const treePos = [];
  while (treePos.length < 110) {
    const a = treeRand() * Math.PI * 2;
    const r = 27 + treeRand() * 22;
    const x = Math.cos(a) * r;
    const z = Math.sin(a) * r;
    if (z > 16 && Math.abs(x) < 7) continue;
    treePos.push([x, z, 0.8 + treeRand() * 0.7]);
  }
  const trunkMesh = new THREE.InstancedMesh(
    new THREE.CylinderGeometry(0.16, 0.26, 1.5, 10), wood, treePos.length);
  const pineMesh = new THREE.InstancedMesh(
    new THREE.ConeGeometry(1.5, 4.2, 14), mat(0x1e3329), treePos.length);
  const pineTopMesh = new THREE.InstancedMesh(
    new THREE.ConeGeometry(1.02, 2.9, 12), mat(0x243d2f), treePos.length);
  treePos.forEach((p, i) => {
    dummy.position.set(p[0], 0.7 * p[2], p[1]);
    dummy.scale.setScalar(p[2]);
    dummy.rotation.set(0, treeRand() * 3, 0);
    dummy.updateMatrix();
    trunkMesh.setMatrixAt(i, dummy.matrix);
    dummy.position.set(p[0], 3.4 * p[2], p[1]);
    dummy.updateMatrix();
    pineMesh.setMatrixAt(i, dummy.matrix);
    dummy.position.set(p[0], 5.4 * p[2], p[1]);
    dummy.updateMatrix();
    pineTopMesh.setMatrixAt(i, dummy.matrix);
  });
  dummy.scale.setScalar(1);
  dummy.rotation.set(0, 0, 0);
  trunkMesh.frustumCulled = false;
  pineMesh.frustumCulled = false;
  pineTopMesh.frustumCulled = false;
  castle.add(trunkMesh, pineMesh, pineTopMesh);

  /* Defenders manning the south wall, returning arrow fire */
  const defenders = [];
  for (let x = -16; x <= 16; x += 2.3) {
    if (Math.abs(x) < 3.2) continue;
    defenders.push({ x, y: 6, z: 17.55, phase: x * 1.7 });
  }
  defenders.push({ x: -1.1, y: 9.1, z: 18, phase: 2.9 });
  defenders.push({ x: 1.1, y: 9.1, z: 18, phase: 4.1 });
  const defenderBodyGeo = new THREE.CapsuleGeometry(0.3, 0.65, 5, 12);
  defenderBodyGeo.translate(0, 0.68, 0);
  const defBody = new THREE.InstancedMesh(defenderBodyGeo, mat(0x4a6d94), defenders.length);
  const defHead = new THREE.InstancedMesh(new THREE.SphereGeometry(0.24, 16, 12), mat(0xa88a6e), defenders.length);
  const defHelm = new THREE.InstancedMesh(new THREE.ConeGeometry(0.3, 0.38, 18), mat(0x9db2c8, { metalness: 0.5, roughness: 0.4 }), defenders.length);
  const defStock = new THREE.InstancedMesh(new THREE.BoxGeometry(0.09, 0.09, 0.95), wood, defenders.length);
  const defProd = new THREE.InstancedMesh(new THREE.BoxGeometry(0.72, 0.07, 0.09), wood, defenders.length);
  [defBody, defHead, defHelm, defStock, defProd].forEach((m) => { m.frustumCulled = false; castle.add(m); });

  function updateDefenders(t) {
    const parts = [
      [defHead, 0, 1.5, 0],
      [defHelm, 0, 1.74, 0],
      [defStock, 0, 1.18, 0.42],
      [defProd, 0, 1.18, 0.85],
    ];
    defenders.forEach((d, i) => {
      const bob = Math.abs(Math.sin(t * 0.003 + d.phase)) * 0.04;
      const rotY = Math.sin(t * 0.0009 + d.phase) * 0.14;
      tmpBodyPos.set(d.x, d.y + bob, d.z);
      dummy.position.copy(tmpBodyPos);
      dummy.rotation.set(0, rotY, 0);
      dummy.quaternion.identity();
      dummy.scale.setScalar(1);
      dummy.updateMatrix();
      defBody.setMatrixAt(i, dummy.matrix);
      parts.forEach(([im, ox, oy, oz]) => {
        tmpOffset.set(ox, oy, oz).applyAxisAngle(UP_AXIS, rotY).add(tmpBodyPos);
        dummy.position.copy(tmpOffset);
        dummy.updateMatrix();
        im.setMatrixAt(i, dummy.matrix);
      });
    });
    [defBody, defHead, defHelm, defStock, defProd].forEach((m) => {
      m.instanceMatrix.needsUpdate = true;
    });
  }

  const arrowGeo = new THREE.ConeGeometry(0.045, 0.8, 10);
  arrowGeo.translate(0, 0.4, 0);
  const ARROWS = 18;
  const arrowMesh = new THREE.InstancedMesh(arrowGeo, mat(0xd8e2ec), ARROWS);
  arrowMesh.frustumCulled = false;
  castle.add(arrowMesh);
  const arrowData = [];
  for (let i = 0; i < ARROWS; i++) {
    arrowData.push({
      def: i % defenders.length, off: i * 0.83,
      dur: 1.35 + (i % 3) * 0.15, tgt: (i * 7 + 3) % HORDE,
    });
  }
  dummy.scale.setScalar(0);
  dummy.updateMatrix();
  for (let i = 0; i < ARROWS; i++) arrowMesh.setMatrixAt(i, dummy.matrix);
  dummy.scale.setScalar(1);
  const _p1 = new THREE.Vector3();
  const _p2 = new THREE.Vector3();
  const _dir = new THREE.Vector3();

  function updateArrows(t) {
    arrowData.forEach((a, i) => {
      const d = defenders[a.def];
      const f = (((t / 1000) + a.off) % a.dur) / a.dur;
      if (f > 0.9) {
        dummy.scale.setScalar(0);
        dummy.position.set(d.x, d.y + 1.5, d.z + 0.7);
        dummy.updateMatrix();
        arrowMesh.setMatrixAt(i, dummy.matrix);
        dummy.scale.setScalar(1);
        return;
      }
      const hd = horde[a.tgt];
      const tz = 46 - hd.z0 * 0.7;
      const at = (fr, out) => {
        out.set(
          d.x + (hd.x - d.x) * fr,
          d.y + 1.55 + (1.2 - (d.y + 1.55)) * fr + Math.sin(Math.PI * fr) * 5,
          (d.z + 0.7) + (tz - (d.z + 0.7)) * fr);
        return out;
      };
      at(f, _p1);
      at(Math.min(f + 0.03, 1), _p2);
      _dir.subVectors(_p2, _p1).normalize();
      dummy.position.copy(_p1);
      dummy.quaternion.setFromUnitVectors(UP_AXIS, _dir);
      dummy.updateMatrix();
      arrowMesh.setMatrixAt(i, dummy.matrix);
      dummy.quaternion.identity();
    });
    arrowMesh.instanceMatrix.needsUpdate = true;
  }

  /* Catapults on the wall walkway, lobbing flaming shot at the horde */
  const catapults = [];
  function makeCatapult(x, z, tx, tz, off) {
    const g = new THREE.Group();
    g.position.set(x, 6, z);
    castle.add(g);
    box(1.7, 0.45, 2.3, stoneDark, 0, 0.22, 0, g);
    [-0.55, 0.55].forEach((lx) => {
      const legA = box(0.2, 2.0, 0.2, wood, lx, 1.2, -0.55, g);
      legA.rotation.x = -0.35;
      const legB = box(0.2, 2.0, 0.2, wood, lx, 1.2, 0.55, g);
      legB.rotation.x = 0.35;
    });
    const axle = new THREE.Mesh(new THREE.CylinderGeometry(0.09, 0.09, 1.5, 8), darkMat);
    axle.rotation.z = Math.PI / 2;
    axle.position.y = 1.75;
    g.add(axle);
    const arm = new THREE.Group();
    arm.position.set(0, 1.75, 0);
    arm.rotation.x = -0.95;
    g.add(arm);
    box(0.16, 3.0, 0.16, wood, 0, 1.05, 0, arm);
    box(0.55, 0.16, 0.55, stoneDark, 0, 2.5, 0, arm);
    box(0.48, 0.48, 0.48, darkMat, 0, -0.5, 0, arm);
    const proj = new THREE.Mesh(new THREE.SphereGeometry(0.22, 18, 14), flameMat);
    const glow = new THREE.Sprite(new THREE.SpriteMaterial({
      map: new THREE.CanvasTexture(glowCanvas), color: 0xffa64d,
      transparent: true, depthWrite: false,
    }));
    glow.scale.setScalar(2.4);
    proj.add(glow);
    castle.add(proj);
    const flashMat = new THREE.MeshBasicMaterial({
      color: 0xffb454, transparent: true, opacity: 0, depthWrite: false,
    });
    const flash = new THREE.Mesh(new THREE.SphereGeometry(0.35, 20, 16), flashMat);
    castle.add(flash);
    const catapult = { arm, proj, flash, flashMat, x, z, tx, tz, off };
    catapults.push(catapult);
    return catapult;
  }
  makeCatapult(-10, 17.7, -13, 36, 0);
  makeCatapult(11, 17.7, 12, 40, 2.3);

  function updateCatapult(c, t) {
    const CYCLE = 4.6;
    const ph = ((t / 1000) + c.off) % CYCLE;
    let theta;
    if (ph < 2.6) {
      theta = -1.0 + (ph / 2.6) * 0.06;
    } else if (ph < 2.85) {
      const f = (ph - 2.6) / 0.25;
      theta = -0.94 + (1 - Math.pow(1 - f, 3)) * 1.8;
    } else {
      const f = Math.min((ph - 2.85) / 1.75, 1);
      const s = f * f * (3 - 2 * f);
      theta = 0.86 - s * 1.86;
    }
    c.arm.rotation.x = theta;
    const pivotY = 7.75;
    const bucket = (th) => new THREE.Vector3(
      c.x, pivotY + Math.cos(th) * 2.55, c.z + Math.sin(th) * 2.55);
    if (ph < 2.68) {
      c.proj.position.copy(bucket(theta));
      c.proj.scale.setScalar(1);
    } else {
      const f = (ph - 2.68) / 1.05;
      if (f >= 1) {
        c.proj.scale.setScalar(0.001);
      } else {
        const start = bucket(0.6);
        c.proj.position.set(
          start.x + (c.tx - start.x) * f,
          start.y + (0.3 - start.y) * f + Math.sin(Math.PI * f) * 7,
          start.z + (c.tz - start.z) * f);
        c.proj.scale.setScalar(1);
      }
    }
    if (ph > 3.73 && ph < 4.15) {
      const f2 = (ph - 3.73) / 0.42;
      c.flash.position.set(c.tx, 0.6, c.tz);
      c.flash.scale.setScalar(0.5 + f2 * 3.2);
      c.flashMat.opacity = (1 - f2) * 0.85;
    } else {
      c.flashMat.opacity = 0;
    }
  }

  /* Camera journey: south road, gate, ward banners, great hall, armory,
     keep door, a compressed spiral ascent, then the parapet over the horde.
     Scene beats are paced per section by remapJourney below. */
  const pathPts = [
    new THREE.Vector3(-5, 7, 52),
    new THREE.Vector3(-3, 4.5, 34),
    new THREE.Vector3(-1, 3, 23),
    new THREE.Vector3(0, 2.3, 15),
    new THREE.Vector3(2, 2.6, 8),
    new THREE.Vector3(-6, 3.4, 6.5),
    new THREE.Vector3(-11.3, 2.6, 3.2),
    new THREE.Vector3(-11.5, 2.5, -2),
    new THREE.Vector3(-11.5, 2.9, -8.5),
    new THREE.Vector3(-4, 3.6, -18),
    new THREE.Vector3(8, 3.6, -18),
    new THREE.Vector3(11.8, 2.7, -7),
    new THREE.Vector3(12.6, 2.5, -4.5),
    new THREE.Vector3(13.2, 2.5, 0.5),
    new THREE.Vector3(12.2, 2.4, 4.8),
    new THREE.Vector3(4, 3.2, 1),
    new THREE.Vector3(2.5, 3.2, -2.5),
    new THREE.Vector3(1.5, 2.6, -0.5),
  ];
  const lookPts = [
    new THREE.Vector3(2.5, 4.5, 18),
    new THREE.Vector3(0.5, 4, 18),
    new THREE.Vector3(0, 3.5, 10),
    new THREE.Vector3(0, 3, 2),
    new THREE.Vector3(-1, 3.5, -4),
    new THREE.Vector3(-11.5, 3.5, 0),
    new THREE.Vector3(-11.5, 2.4, -3),
    new THREE.Vector3(-11.5, 2.4, -6.5),
    new THREE.Vector3(2, 3.8, -16),
    new THREE.Vector3(8, 3.8, -18),
    new THREE.Vector3(11.8, 2.6, -9),
    new THREE.Vector3(12.8, 2.3, -3),
    new THREE.Vector3(12.6, 2.3, 2.5),
    new THREE.Vector3(11.8, 2.4, 5),
    new THREE.Vector3(2, 3.5, -3),
    new THREE.Vector3(0, 3.5, -3.5),
    new THREE.Vector3(0, 3, -3.5),
    new THREE.Vector3(0, 4, -5),
  ];
  // Spiral ascent around the keep: 1.25 turns (the stair itself winds
  // further). Dense samples so the curve hugs the helix instead of
  // cutting chords through the tower, and the ascent no longer eats
  // most of the scroll.
  for (let k = 1; k <= 36; k++) {
    const f = k / 36;
    const a = 0.4 + f * (Math.PI * 2.5);
    const y = 2.2 + f * 16.1;
    pathPts.push(new THREE.Vector3(Math.sin(a) * 13, y, -10 + Math.cos(a) * 13));
    // Look along the climb and out over the ward: tangent plus outward bias
    lookPts.push(
      new THREE.Vector3(
        Math.sin(a) * 20 + Math.cos(a) * 11,
        y + 0.4,
        -10 + Math.cos(a) * 20 - Math.sin(a) * 11
      )
    );
  }
  // Rim walk from the north-east top, around the east side to the south,
  // then out over the horde
  [1.55, 1.1, 0.6, 0.15].forEach((a, i) => {
    pathPts.push(new THREE.Vector3(Math.sin(a) * 8, 18.5 + i * 0.12, -10 + Math.cos(a) * 8));
    lookPts.push(new THREE.Vector3(0, 14, -10));
  });
  pathPts.push(new THREE.Vector3(0, 19.2, -3));
  pathPts.push(new THREE.Vector3(0, 19.6, -2.6));
  lookPts.push(new THREE.Vector3(0, 7, 18));
  lookPts.push(new THREE.Vector3(0, 1, 38));
  const path = new THREE.CatmullRomCurve3(pathPts);
  const lookPath = new THREE.CatmullRomCurve3(lookPts);

  let journey = 0;
  let journeyTarget = 0;
  // Section-synced pacing: page progress -> journey progress, keyframed so
  // the gate swing lands in the hero exit, ward banners in capabilities,
  // hall/armory passes in quickstart/safety, and the spiral only where
  // the story ascends. Keys: [page fraction, journey fraction].
  // Keys tuned to measured section offsets: problem .272, capabilities
  // .455, quickstart .645, safety .798, autonomy .939 (page fractions).
  const JOURNEY_KEYS = [
    [0, 0], [0.17, 0.07], [0.272, 0.1], [0.455, 0.22],
    [0.645, 0.4], [0.798, 0.5], [0.939, 0.68], [1, 1],
  ];
  let journeyRaw = 0;
  const remapJourney = (p) => {
    for (let i = 1; i < JOURNEY_KEYS.length; i++) {
      const [p1, j1] = JOURNEY_KEYS[i - 1];
      const [p2, j2] = JOURNEY_KEYS[i];
      if (p <= p2) return j1 + ((j2 - j1) * (p - p1)) / (p2 - p1);
    }
    return 1;
  };
  window.__setJourneyProg = (v) => {
    journeyRaw = v;
    journeyTarget = remapJourney(v);
  };
  // Read-only state probe for automated verification (no secrets, no control)
  window.__wkDebug = () => ({
    z: +camera.position.z.toFixed(2),
    x: +camera.position.x.toFixed(2),
    y: +camera.position.y.toFixed(2),
    door: +gateDoorL.rotation.y.toFixed(3),
    journey: +journey.toFixed(3),
    target: +journeyTarget.toFixed(3),
    raw: +journeyRaw.toFixed(3),
  });

  function resize() {
    const w = window.innerWidth;
    const h = window.innerHeight;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.fov = camera.aspect < 0.8 ? 68 : 55;
    camera.updateProjectionMatrix();
    rainMat.uniforms.uFactor.value =
      renderer.domElement.height / (2 * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)));
  }
  resize();
  window.addEventListener("resize", resize);

  const tmpLook = new THREE.Vector3();
  const tmpBodyPos = new THREE.Vector3();
  const tmpOffset = new THREE.Vector3();
  const UP_AXIS = new THREE.Vector3(0, 1, 0);
  let lastT = 0;
  function placeCamera(t) {
    const p = Math.min(Math.max(journey, 0.001), 0.999);
    path.getPointAt(p, camera.position);
    if (!reduced) camera.position.y += Math.sin(t * 0.0006) * 0.05;
    lookPath.getPointAt(p, tmpLook);
    camera.lookAt(tmpLook);
    // Gates: closed when the camera is far south, swung wide by the time
    // it reaches the threshold, closed again on the scroll back up.
    const go = THREE.MathUtils.clamp((30 - camera.position.z) / 11, 0, 1);
    const gs = go * go * (3 - 2 * go);
    gateDoorL.rotation.y = gs * 1.85;
    gateDoorR.rotation.y = -gs * 1.85;
  }

  // Horde march with spawn materialization: figures rise and scale in
  // out of the cyberspace rain at the far band instead of popping in.
  function updateHorde(t, dt) {
    horde.forEach((d, i) => {
      d.z0 += dt * d.speed;
      if (d.z0 >= 34) { d.z0 -= 34; d.spawn = 0; }
      d.spawn += dt;
      const z = 46 - d.z0 * 0.7;
      const sf = Math.min(d.spawn / 1.1, 1);
      const se = sf * sf * (3 - 2 * sf);
      const bob = Math.abs(Math.sin(t * 0.006 + d.phase)) * 0.12;
      const rotY = Math.PI + Math.sin(t * 0.001 + d.phase) * 0.15;
      const eff = Math.max(d.scale * se, 0.0001);
      tmpBodyPos.set(d.x, bob - 1.7 * (1 - se), z);
      dummy.position.copy(tmpBodyPos);
      dummy.rotation.set(0, rotY, 0);
      dummy.scale.setScalar(eff);
      dummy.updateMatrix();
      hordeBody.setMatrixAt(i, dummy.matrix);
      tmpOffset.set(0, 1.62, 0).multiplyScalar(eff)
        .applyAxisAngle(UP_AXIS, rotY).add(tmpBodyPos);
      dummy.position.copy(tmpOffset);
      dummy.updateMatrix();
      hordeHead.setMatrixAt(i, dummy.matrix);
      tmpOffset.set(0, 1.62, 0.26).multiplyScalar(eff)
        .applyAxisAngle(UP_AXIS, rotY).add(tmpBodyPos);
      dummy.position.copy(tmpOffset);
      dummy.updateMatrix();
      hordeVisor.setMatrixAt(i, dummy.matrix);
      if (i % 3 === 0) {
        tmpOffset.set(0.52, 0.95, 0.18).multiplyScalar(eff)
          .applyAxisAngle(UP_AXIS, rotY).add(tmpBodyPos);
        dummy.position.copy(tmpOffset);
        dummy.rotation.set(0.45, rotY, 0.12);
        dummy.scale.setScalar(eff);
        dummy.updateMatrix();
        hordeSpear.setMatrixAt((i / 3) | 0, dummy.matrix);
      }
    });
    hordeBody.instanceMatrix.needsUpdate = true;
    hordeHead.instanceMatrix.needsUpdate = true;
    hordeVisor.instanceMatrix.needsUpdate = true;
    hordeSpear.instanceMatrix.needsUpdate = true;
  }

  function frame(t) {
    requestAnimationFrame(frame);
    journey += (journeyTarget - journey) * 0.07;
    placeCamera(t);
    if (!reduced) {
      banners.forEach((b, i) => {
        b.rotation.x = Math.sin(t * 0.0011 + i * 1.7) * 0.05;
      });
      flames.forEach((f, i) => {
        const w = Math.sin(t * 0.012 + i * 2.3);
        f.scale.set(1 + w * 0.12, 1.45 + w * 0.22, 1 + w * 0.12);
      });
      const dt = Math.min((t - lastT) / 1000, 0.05) || 0.016;
      lastT = t;
      updateHorde(t, dt);
      rainData.forEach((p, i) => {
        p.y -= p.speed * dt;
        if (p.y < 0.2) p.y = 12 + Math.random() * 3;
        rainPos[i * 3 + 1] = p.y;
      });
      rainGeo.attributes.position.needsUpdate = true;
      portalMat.uniforms.uTime.value = t * 0.001;
      gateLight.intensity = 24 + Math.sin(t * 0.013 + 1.3) * 3.5;
      catapults.forEach((c) => updateCatapult(c, t));
      updateDefenders(t);
      updateArrows(t);
    }
    renderer.render(scene, camera);
  }
  updateDefenders(0);
  updateHorde(0, 0);
  placeCamera(0);
  renderer.render(scene, camera);
  requestAnimationFrame(frame);
}

try {
  initScene();
} catch {
  // Hero renders without WebGL too; the gradient carries it.
}

/* ---------- Nav background on scroll ---------- */
const nav = document.getElementById("topnav");
const onScroll = () => nav.classList.toggle("scrolled", window.scrollY > 40);
window.addEventListener("scroll", onScroll, { passive: true });
onScroll();

/* ---------- Scroll progress bar ---------- */
const progressBar = document.getElementById("progress");
function updateProgress() {
  const max = document.documentElement.scrollHeight - window.innerHeight;
  const p = max > 0 ? window.scrollY / max : 0;
  if (progressBar) progressBar.style.transform = `scaleX(${p})`;
}
window.addEventListener("scroll", updateProgress, { passive: true });
updateProgress();

/* ---------- GSAP scroll choreography (progressive enhancement) ---------- */
const gsapOK = Boolean(window.gsap && window.ScrollTrigger) && !reduced;
if (gsapOK) {
  const { gsap, ScrollTrigger } = window;
  gsap.registerPlugin(ScrollTrigger);

  let lenis = null;
  if (window.Lenis) {
    lenis = new window.Lenis({ duration: 1.15, smoothWheel: true, anchors: true });
    window.__lenis = lenis;
    lenis.on("scroll", ScrollTrigger.update);
    gsap.ticker.add((time) => lenis.raf(time * 1000));
    gsap.ticker.lagSmoothing(0);
    document.querySelectorAll('a[href^="#"]').forEach((a) => {
      a.addEventListener("click", (e) => {
        const target = document.querySelector(a.getAttribute("href"));
        if (target) {
          e.preventDefault();
          history.pushState(null, "", a.getAttribute("href"));
          lenis.scrollTo(target, { offset: -64 });
        }
      });
    });
  }

  // Journey progress across the whole page drives the castle camera
  ScrollTrigger.create({
    trigger: document.body,
    start: "top top",
    end: "bottom bottom",
    onUpdate: (self) => {
      if (window.__setJourneyProg) window.__setJourneyProg(self.progress);
    },
  });

  // Hero copy exits as the visitor leaves the outer walls
  gsap.timeline({
    defaults: { ease: "none" },
    scrollTrigger: {
      trigger: ".hero",
      start: "top top",
      end: "bottom top",
      scrub: 0.8,
    },
  })
    .to(".hero-inner", { y: -80, opacity: 0 }, 0)
    .to(".scroll-hint", { opacity: 0 }, 0);

  // Hero entrance on load
  gsap.fromTo(
    ".hero .reveal",
    { opacity: 0, y: 36 },
    { opacity: 1, y: 0, duration: 1, stagger: 0.12, ease: "power3.out", delay: 0.1 }
  );

  // Batched staggered reveals below the hero
  const revealEls = gsap.utils.toArray(".reveal")
    .filter((el) => !el.closest(".hero"));
  gsap.set(revealEls, { opacity: 0, y: 44 });
  ScrollTrigger.batch(revealEls, {
    start: "top 88%",
    once: true,
    onEnter: (batch) => gsap.to(batch, {
      opacity: 1, y: 0, duration: 0.9, stagger: 0.09,
      ease: "power3.out", overwrite: true,
    }),
  });

  // Scrubbed parallax ghost words
  gsap.utils.toArray("[data-parallax]").forEach((el) => {
    gsap.to(el, {
      xPercent: parseFloat(el.dataset.parallax) || 0,
      ease: "none",
      scrollTrigger: {
        trigger: el.parentElement,
        start: "top bottom",
        end: "bottom top",
        scrub: true,
      },
    });
  });

  window.addEventListener("load", () => {
    ScrollTrigger.refresh();
    if (lenis && window.location.hash) {
      const target = document.querySelector(window.location.hash);
      if (target) lenis.scrollTo(target, { immediate: true, offset: -64, force: true });
    }
    ScrollTrigger.refresh();
  });
}

/* ---------- Animated counters ---------- */
const counterIO = new IntersectionObserver((entries) => {
  for (const entry of entries) {
    if (!entry.isIntersecting) continue;
    const el = entry.target;
    counterIO.unobserve(el);
    const target = Number(el.dataset.count);
    if (reduced || target === 0) { el.textContent = String(target); continue; }
    const start = performance.now();
    const tick = (now) => {
      const p = Math.min((now - start) / 1200, 1);
      el.textContent = String(Math.round(target * (1 - Math.pow(1 - p, 3))));
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }
}, { threshold: 0.4 });
document.querySelectorAll("[data-count]").forEach((el) => counterIO.observe(el));

/* ---------- Terminal typing ---------- */
const cmds = document.querySelectorAll(".term-body .cmd");
if (cmds.length && !reduced) {
  const termIO = new IntersectionObserver((entries) => {
    if (!entries[0].isIntersecting) return;
    termIO.disconnect();
    let delay = 300;
    cmds.forEach((cmd) => {
      const text = cmd.dataset.type || "";
      const out = cmd.nextElementSibling;
      window.setTimeout(() => {
        cmd.classList.add("typing");
        let i = 0;
        const type = window.setInterval(() => {
          i += 1;
          cmd.textContent = text.slice(0, i);
          if (i >= text.length) {
            window.clearInterval(type);
            cmd.classList.remove("typing");
            if (out) out.classList.add("show");
          }
        }, 34);
      }, delay);
      delay += text.length * 34 + 650;
    });
  }, { threshold: 0.3 });
  termIO.observe(document.querySelector(".terminal"));
} else {
  cmds.forEach((cmd) => {
    cmd.textContent = cmd.dataset.type || "";
    if (cmd.nextElementSibling) cmd.nextElementSibling.classList.add("show");
  });
}
