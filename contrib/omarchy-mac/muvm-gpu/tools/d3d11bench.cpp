// d3d11bench: windowed D3D11 benchmark for DXVK checks. Draws a full-screen pixel-shader workload
// (ITER loop iterations per pixel) plus instanced triangles, presents without vsync, prints fps.
// usage: d3d11bench.exe [seconds=10] [width=1920] [height=1080] [iter=64]
#include <windows.h>
#include <d3d11.h>
#include <dxgi.h>
#include <d3dcompiler.h>
#include <cstdio>
#include <cstdlib>

static const char *kShader = R"(
cbuffer C : register(b0) { float t; float iter; float2 res; };
struct V { float4 p : SV_Position; float2 uv : UV; };
V vs(uint id : SV_VertexID) {
  V o; float2 uv = float2((id << 1) & 2, id & 2);
  o.p = float4(uv * float2(2, -2) + float2(-1, 1), 0, 1); o.uv = uv; return o; }
float4 ps(V i) : SV_Target {
  float2 z = (i.uv - 0.5) * 3.0; float3 c = 0;
  for (int k = 0; k < (int)iter; k++) {
    z = float2(z.x * z.x - z.y * z.y, 2 * z.x * z.y) + float2(sin(t * 0.3), cos(t * 0.2)) * 0.7;
    c += 0.02 * float3(sin(z.x + t), cos(z.y), sin(z.x * z.y)); }
  return float4(saturate(c), 1); }
)";

static LRESULT CALLBACK wndproc(HWND h, UINT m, WPARAM w, LPARAM l) {
  if (m == WM_DESTROY) { PostQuitMessage(0); return 0; }
  return DefWindowProcA(h, m, w, l);
}

int main(int argc, char **argv) {
  double secs = argc > 1 ? atof(argv[1]) : 10; int W = argc > 2 ? atoi(argv[2]) : 1920;
  int H = argc > 3 ? atoi(argv[3]) : 1080; float iter = argc > 4 ? (float)atof(argv[4]) : 64;
  WNDCLASSA wc = {}; wc.lpfnWndProc = wndproc; wc.hInstance = GetModuleHandleA(0); wc.lpszClassName = "d3d11bench";
  RegisterClassA(&wc);
  RECT r = {0, 0, W, H}; AdjustWindowRect(&r, WS_OVERLAPPEDWINDOW, FALSE);
  HWND hwnd = CreateWindowA("d3d11bench", "d3d11bench", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 0, 0, r.right - r.left, r.bottom - r.top, 0, 0, wc.hInstance, 0);
  DXGI_SWAP_CHAIN_DESC sd = {}; sd.BufferCount = 2; sd.BufferDesc.Width = W; sd.BufferDesc.Height = H;
  sd.BufferDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM; sd.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
  sd.OutputWindow = hwnd; sd.SampleDesc.Count = 1; sd.Windowed = TRUE; sd.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;
  ID3D11Device *dev; ID3D11DeviceContext *ctx; IDXGISwapChain *sc; D3D_FEATURE_LEVEL fl;
  HRESULT hr = D3D11CreateDeviceAndSwapChain(0, D3D_DRIVER_TYPE_HARDWARE, 0, 0, 0, 0, D3D11_SDK_VERSION, &sd, &sc, &dev, &fl, &ctx);
  if (FAILED(hr)) { printf("D3D11CreateDeviceAndSwapChain failed 0x%08lx\n", hr); return 1; }
  IDXGIDevice *xd; IDXGIAdapter *ad; DXGI_ADAPTER_DESC adesc;
  dev->QueryInterface(__uuidof(IDXGIDevice), (void **)&xd); xd->GetAdapter(&ad); ad->GetDesc(&adesc);
  printf("adapter: %ls  feature level 0x%x\n", adesc.Description, fl); fflush(stdout);
  ID3DBlob *vsb, *psb, *err;
  if (FAILED(D3DCompile(kShader, strlen(kShader), 0, 0, 0, "vs", "vs_5_0", 0, 0, &vsb, &err)) ||
      FAILED(D3DCompile(kShader, strlen(kShader), 0, 0, 0, "ps", "ps_5_0", 0, 0, &psb, &err))) {
    printf("compile failed: %s\n", err ? (char *)err->GetBufferPointer() : "?"); return 1; }
  ID3D11VertexShader *vs; ID3D11PixelShader *ps;
  dev->CreateVertexShader(vsb->GetBufferPointer(), vsb->GetBufferSize(), 0, &vs);
  dev->CreatePixelShader(psb->GetBufferPointer(), psb->GetBufferSize(), 0, &ps);
  D3D11_BUFFER_DESC bd = {}; bd.ByteWidth = 16; bd.Usage = D3D11_USAGE_DYNAMIC; bd.BindFlags = D3D11_BIND_CONSTANT_BUFFER; bd.CPUAccessFlags = D3D11_CPU_ACCESS_WRITE;
  ID3D11Buffer *cb; dev->CreateBuffer(&bd, 0, &cb);
  ID3D11Texture2D *bb; sc->GetBuffer(0, __uuidof(ID3D11Texture2D), (void **)&bb);
  ID3D11RenderTargetView *rtv; dev->CreateRenderTargetView(bb, 0, &rtv);
  D3D11_VIEWPORT vp = {0, 0, (float)W, (float)H, 0, 1};
  LARGE_INTEGER f, t0, t1, tl; QueryPerformanceFrequency(&f); QueryPerformanceCounter(&t0); tl = t0;
  long frames = 0, lastf = 0; MSG msg;
  for (;;) {
    while (PeekMessageA(&msg, 0, 0, 0, PM_REMOVE)) { if (msg.message == WM_QUIT) goto done; DispatchMessageA(&msg); }
    QueryPerformanceCounter(&t1); double el = double(t1.QuadPart - t0.QuadPart) / f.QuadPart;
    if (el >= secs) break;
    D3D11_MAPPED_SUBRESOURCE m; ctx->Map(cb, 0, D3D11_MAP_WRITE_DISCARD, 0, &m);
    float c[4] = {(float)el, iter, (float)W, (float)H}; memcpy(m.pData, c, 16); ctx->Unmap(cb, 0);
    ctx->OMSetRenderTargets(1, &rtv, 0); ctx->RSSetViewports(1, &vp);
    ctx->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ctx->VSSetShader(vs, 0, 0); ctx->PSSetShader(ps, 0, 0); ctx->PSSetConstantBuffers(0, 1, &cb);
    ctx->Draw(3, 0);
    sc->Present(0, 0); frames++;
    double seg = double(t1.QuadPart - tl.QuadPart) / f.QuadPart;
    if (seg >= 2.0) { printf("  %.1f fps\n", (frames - lastf) / seg); fflush(stdout); tl = t1; lastf = frames; }
  }
done:
  QueryPerformanceCounter(&t1);
  printf("RESULT frames=%ld seconds=%.2f fps=%.1f size=%dx%d iter=%.0f\n", frames, double(t1.QuadPart - t0.QuadPart) / f.QuadPart,
         frames / (double(t1.QuadPart - t0.QuadPart) / f.QuadPart), W, H, iter);
  return 0;
}
