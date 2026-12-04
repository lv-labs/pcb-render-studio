import {
  AmbientLight, Color, DirectionalLight, Group, Mesh, OrthographicCamera, Quaternion,
  Raycaster, Scene, Vector2, Vector3, WebGLRenderer, type Object3D,
} from "three";
import type { CameraOverride, ProjectSettings, Rotation, Vec3 } from "./setup";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { OutlinePass } from "three/addons/postprocessing/OutlinePass.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";

export type View = { name: string; frame: number; rotation: Rotation };
export type Mount = "through-hole" | "smd" | "other";
export type Part = {
  id: string;
  label: string;
  mount: Mount;
  value?: string;
  footprint?: string;
  models?: { id: string; label: string }[];
};
export type PreviewBoard = { id: string; label: string; zMm: number; parts: Part[] };
export type Project = {
  name: string;
  pivot: Vec3;
  camera: CameraOverride & { aspect: number };
  boards: PreviewBoard[];
  settings: ProjectSettings;
  renderSize?: [number, number];
  fromCache?: boolean;
  views: View[];
};

export class Preview {
  private readonly scene = new Scene();
  private readonly camera = new OrthographicCamera();
  private readonly pivot = new Group();
  private readonly renderer = new WebGLRenderer({ antialias: true, alpha: true });
  private readonly composer = new EffectComposer(this.renderer);
  private readonly outline = new OutlinePass(new Vector2(1, 1), this.scene, this.camera);
  private readonly raycaster = new Raycaster();
  private readonly meshes: Mesh[] = [];
  private readonly smdParts = new Set<string>();
  private readonly renderFrame = document.createElement("div");
  private readonly pan = new Vector2();
  private asset?: Group;
  private controls?: OrbitControls;
  private aspect = 1;
  private scale = 1;
  private interactive = false;
  private restoring = false;
  private moved = false;
  private width = 0;
  private height = 0;

  constructor(
    private readonly container: HTMLElement,
    onPick: (id: string) => void,
    private readonly onCameraChange: () => void,
  ) {
    this.renderer.setClearColor(0, 0);
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.composer.setPixelRatio(this.renderer.getPixelRatio());
    this.composer.addPass(new RenderPass(this.scene, this.camera));
    this.outline.edgeStrength = 3.5;
    this.outline.edgeThickness = 1;
    this.outline.visibleEdgeColor = new Color("#a4ef88");
    this.outline.hiddenEdgeColor = new Color("#000000");
    this.composer.addPass(this.outline);
    this.composer.addPass(new OutputPass());
    const key = new DirectionalLight("#fff6dc", 3);
    key.position.set(0.2, 0.14, 0.24);
    const fill = new DirectionalLight("#c7dcff", 1.25);
    fill.position.set(-0.2, 0.03, 0.08);
    this.scene.add(this.pivot, key, fill, new AmbientLight("#e0e7ef", 2.4));
    this.renderFrame.className = "render-frame";
    this.renderFrame.setAttribute("aria-hidden", "true");
    this.container.append(this.renderer.domElement, this.renderFrame);
    new ResizeObserver(() => this.draw()).observe(this.container);
    this.bindTrackpad();
    const pointerStart = new Vector2();
    let picking = false;
    container.addEventListener("pointerdown", (event) => {
      picking = event.isPrimary && event.button === 0;
      pointerStart.set(event.clientX, event.clientY);
    });
    container.addEventListener("pointermove", (event) => {
      if (Math.hypot(event.clientX - pointerStart.x, event.clientY - pointerStart.y) > 4) picking = false;
    });
    container.addEventListener("pointercancel", () => { picking = false; });
    container.addEventListener("click", (event) => {
      if (!picking || !this.interactive) return;
      picking = false;
      const bounds = this.renderer.domElement.getBoundingClientRect();
      if (event.clientX < bounds.left || event.clientX >= bounds.right ||
          event.clientY < bounds.top || event.clientY >= bounds.bottom) return;
      this.raycaster.setFromCamera(new Vector2(
        (event.clientX - bounds.left) / bounds.width * 2 - 1,
        1 - (event.clientY - bounds.top) / bounds.height * 2,
      ), this.camera);
      const first = this.raycaster.intersectObjects(this.meshes.filter((mesh) => mesh.visible), false)[0];
      const data = first?.object.userData;
      const id = data?.studioModel ?? data?.studioPart;
      if (typeof id === "string" && !this.smdParts.has(data?.studioPart)) onPick(id);
    });
  }

  async load(project: Project, data: ArrayBuffer) {
    const gltf = await new GLTFLoader().parseAsync(data, "");
    if (this.asset) {
      this.pivot.remove(this.asset);
      const geometries = new Set(this.meshes.map((mesh) => mesh.geometry));
      const materials = new Set(this.meshes.flatMap((mesh) => mesh.material));
      for (const geometry of geometries) geometry.dispose();
      for (const material of materials) material.dispose();
    }
    this.meshes.length = 0;
    this.smdParts.clear();
    for (const board of project.boards) {
      for (const part of board.parts) {
        if (part.mount === "smd") this.smdParts.add(part.id);
      }
    }
    this.asset = gltf.scene;
    this.asset.position.fromArray(project.pivot).negate();
    this.asset.traverse((object) => {
      if (!(object instanceof Mesh)) return;
      for (const key of ["studioBoard", "studioPart", "studioModel"]) {
        for (let node = object.parent; object.userData[key] === undefined && node; node = node.parent) {
          object.userData[key] = node.userData[key];
        }
      }
      // Older saved previews identify generated solder by the node name.
      for (let node: Object3D | null = object; node; node = node.parent) {
        if (node.userData.studioSolder || node.name.startsWith("SOLDER_")) {
          object.userData.studioSolder = true;
          break;
        }
      }
      this.meshes.push(object);
    });
    this.pivot.position.fromArray(project.pivot);
    this.pivot.add(this.asset);
    this.aspect = project.camera.aspect;
    this.scale = project.camera.scale;
    this.controls?.dispose();
    this.camera.position.fromArray(project.camera.position);
    this.camera.quaternion.fromArray(project.camera.rotation);
    this.camera.up.set(0, 1, 0).applyQuaternion(this.camera.quaternion);
    this.camera.zoom = 1;
    this.camera.near = 0.001;
    this.camera.far = 100;
    this.pan.set(0, 0);

    const controls = new OrbitControls(this.camera, this.container);
    controls.target.copy(this.pivot.position);
    controls.minZoom = 0.2;
    controls.maxZoom = 8;
    controls.enabled = this.interactive;
    controls.update();
    controls.saveState();
    controls.addEventListener("change", () => this.cameraChanged());
    this.controls = controls;
    this.moved = false;
    this.onCameraChange();
  }

  get hasCustomCamera() {
    return this.moved;
  }

  cameraOverride(): CameraOverride | undefined {
    if (this.moved) {
      // Convert the preview's projection shift to a real camera offset for Blender.
      const offset = new Vector3(this.pan.x, this.pan.y, 0).applyQuaternion(this.camera.quaternion);
      return {
        position: this.camera.position.clone().add(offset).toArray(),
        rotation: this.camera.quaternion.toArray(),
        scale: this.scale / this.camera.zoom,
      };
    }
  }

  setInteractive(enabled: boolean) {
    this.interactive = enabled;
    if (this.controls) this.controls.enabled = enabled;
  }

  resetCamera(saved?: CameraOverride) {
    if (!this.controls) return;
    this.restoring = true;
    this.controls.reset();
    this.pan.set(0, 0);
    if (saved) {
      const rotation = new Quaternion().fromArray(saved.rotation);
      const offset = new Vector3().fromArray(saved.position).sub(this.pivot.position)
        .applyQuaternion(rotation.clone().invert());
      // Keep the orbit centered on the board and restore the framing as a projection shift.
      this.pan.set(offset.x, offset.y);
      this.camera.position.set(0, 0, offset.z).applyQuaternion(rotation).add(this.pivot.position);
      this.camera.quaternion.copy(rotation);
      this.camera.zoom = this.scale / saved.scale;
      this.controls.update();
    }
    this.restoring = false;
    this.moved = false;
    this.onCameraChange();
    this.draw();
  }

  update(view: View, hidden: Set<string>, solderHidden: Set<string>, highlights: Set<string>) {
    this.pivot.quaternion.fromArray(view.rotation);
    for (const mesh of this.meshes) {
      const { studioBoard, studioPart, studioModel, studioSolder } = mesh.userData;
      mesh.visible = !hidden.has(studioBoard) && !hidden.has(studioPart) && !hidden.has(studioModel)
        && !(studioSolder && solderHidden.has(studioPart));
    }
    this.outline.selectedObjects = this.meshes.filter((mesh) => {
      const { studioPart, studioModel } = mesh.userData;
      return mesh.visible && !this.smdParts.has(studioPart) && (highlights.has(studioPart) || highlights.has(studioModel));
    });
    this.draw();
  }

  private bindTrackpad() {
    let pinchScale: number | undefined;
    const options = { capture: true, passive: false };
    this.container.addEventListener("wheel", (event) => {
      if (!this.interactive) return;
      // Handle trackpad scrolling before OrbitControls treats the wheel as zoom.
      event.preventDefault();
      event.stopImmediatePropagation();
      if (pinchScale !== undefined) return;

      const mode = event.deltaMode;
      const line = mode === WheelEvent.DOM_DELTA_LINE;
      const page = mode === WheelEvent.DOM_DELTA_PAGE;
      const x = event.deltaX * (page ? this.width : line ? 16 : 1);
      const y = event.deltaY * (page ? this.height : line ? 16 : 1);
      if (event.metaKey || event.ctrlKey) {
        const delta = Math.abs(y) >= Math.abs(x) ? y : x;
        this.zoomBy(Math.exp(-delta * 0.003));
      } else {
        this.panBy(x, y);
      }
    }, options);

    // macOS WebKit sends the overall scale since the pinch began.
    this.container.addEventListener("gesturestart", (event) => {
      if (!this.interactive) return;
      event.preventDefault();
      pinchScale = 1;
    }, options);
    this.container.addEventListener("gesturechange", (event) => {
      if (!this.interactive) return;
      event.preventDefault();
      const { scale } = event as Event & { scale?: number };
      if (typeof scale !== "number" || !Number.isFinite(scale) || scale <= 0) return;
      this.zoomBy(scale / (pinchScale ?? 1));
      pinchScale = scale;
    }, options);
    this.container.addEventListener("gestureend", (event) => {
      if (pinchScale !== undefined) event.preventDefault();
      pinchScale = undefined;
    }, options);
  }

  private panBy(x: number, y: number) {
    if ((!x && !y) || !this.width) return;
    const camera = this.camera;
    const unitsPerPixel = (camera.right - camera.left) / (this.width * camera.zoom);
    this.pan.x += x * unitsPerPixel;
    this.pan.y -= y * unitsPerPixel;
    this.cameraChanged();
  }

  private zoomBy(factor: number) {
    if (!this.controls) return;
    const zoom = Math.max(this.controls.minZoom, Math.min(this.controls.maxZoom, this.camera.zoom * factor));
    if (zoom === this.camera.zoom) return;
    this.camera.zoom = zoom;
    this.cameraChanged();
  }

  private cameraChanged() {
    if (this.restoring) return;
    if (this.controls && !this.controls.target.equals(this.pivot.position)) {
      // Preserve mouse panning without letting it move the centre of rotation.
      const shift = this.controls.target.clone().sub(this.pivot.position);
      this.camera.position.sub(shift);
      this.controls.target.copy(this.pivot.position);
      shift.applyQuaternion(this.camera.quaternion.clone().invert());
      this.pan.x += shift.x;
      this.pan.y += shift.y;
    }
    if (!this.moved) {
      this.moved = true;
      this.onCameraChange();
    }
    this.draw();
  }

  private draw() {
    if (!this.asset) return;
    const width = this.container.clientWidth;
    const height = this.container.clientHeight;
    if (width < 1 || height < 1) return;
    if (width !== this.width || height !== this.height) {
      this.renderer.setSize(width, height);
      this.composer.setSize(width, height);
      this.width = width;
      this.height = height;
    }
    const frameWidth = Math.min(width, height * this.aspect);
    const unitsPerPixel = this.scale * Math.min(1, this.aspect) / frameWidth;
    const halfWidth = width * unitsPerPixel / 2;
    const halfHeight = height * unitsPerPixel / 2;
    this.camera.left = this.pan.x - halfWidth;
    this.camera.right = this.pan.x + halfWidth;
    this.camera.bottom = this.pan.y - halfHeight;
    this.camera.top = this.pan.y + halfHeight;
    this.camera.updateProjectionMatrix();
    this.renderFrame.style.width = `${frameWidth}px`;
    this.renderFrame.style.height = `${frameWidth / this.aspect}px`;
    this.composer.render();
  }
}
