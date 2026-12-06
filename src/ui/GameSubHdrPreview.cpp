// SPDX-License-Identifier: GPL-3.0-only
#include "GameSubHdrPreview.h"
#include "RecordingHudRenderer.h"
#include "veyra/engine/RecordingHud.h"
#include "veyra/Log.h"

#include <QElapsedTimer>
#include <QPointer>
#include <QRegion>
#include <QTimer>
#include <QWindow>
#include <d3d11.h>
#include <d3dcompiler.h>
#include <dcomp.h>
#include <dxgi1_6.h>
#include <wrl/client.h>
#include <algorithm>
#include <array>
#include <utility>

namespace veyra::ui {
namespace {
using Microsoft::WRL::ComPtr;
using engine::RecordingHud;
using engine::RecordingHudImage;
constexpr std::array kChannels{"music", "radio", "npc", "police"};
constexpr int kDefaultNits=300;
constexpr DXGI_FORMAT kSurfaceFormat=DXGI_FORMAT_R16G16B16A16_FLOAT;
constexpr auto kScRgb=DXGI_COLOR_SPACE_RGB_FULL_G10_NONE_P709;
constexpr auto kWindowClass=L"VeyraGameSubHdrPreview";
constexpr char kShader[]=R"(
Texture2D<float4> subtitle : register(t0);
SamplerState bilinear : register(s0);
cbuffer Brightness : register(b0) { float whiteScale; float3 reserved; };
struct Vertex { float4 position : SV_Position; float2 uv : TEXCOORD0; };
Vertex vsMain(uint id : SV_VertexID) {
    Vertex v;
    v.uv = float2((id << 1) & 2, id & 2);
    v.position = float4(v.uv * float2(2, -2) + float2(-1, 1), 0, 1);
    return v;
}
float4 psMain(Vertex input) : SV_Target {
    float4 ink = subtitle.Sample(bilinear, input.uv);
    if (ink.a < 0.00001) return 0;
    float3 srgb = saturate(ink.rgb / ink.a);
    float3 linearInk = lerp(srgb / 12.92, pow((srgb + 0.055) / 1.055, 2.4), step(0.04045, srgb));
    return float4(linearInk * (whiteScale * ink.a), ink.a);
}
)";

LRESULT CALLBACK overlayProc(HWND window, UINT message, WPARAM w, LPARAM l) {
    if (message==WM_NCHITTEST) return HTTRANSPARENT;
    if (message==WM_MOUSEACTIVATE) return MA_NOACTIVATE;
    if (message==WM_ERASEBKGND) return 1;
    return DefWindowProcW(window,message,w,l);
}

HWND createPassiveWindow(HWND owner) {
    const auto module=GetModuleHandleW(nullptr);
    static const bool registered=[module]{
        WNDCLASSW wc{}; wc.lpfnWndProc=overlayProc; wc.hInstance=module; wc.lpszClassName=kWindowClass;
        return RegisterClassW(&wc)!=0 || GetLastError()==ERROR_CLASS_ALREADY_EXISTS;
    }();
    return registered ? CreateWindowExW(WS_EX_NOREDIRECTIONBITMAP|WS_EX_TOOLWINDOW|WS_EX_TRANSPARENT|WS_EX_NOACTIVATE,
        kWindowClass,L"",WS_POPUP,0,0,0,0,owner,nullptr,module,nullptr) : nullptr;
}

// Check the real monitor behind this window; a video HDR toggle alone does not
// imply the Windows compositor is presenting an HDR desktop.
ComPtr<IDXGIAdapter1> hdrAdapter(HMONITOR monitor) {
    ComPtr<IDXGIFactory2> factory;
    if (!monitor || FAILED(CreateDXGIFactory1(IID_PPV_ARGS(&factory)))) return {};
    for (UINT i=0;;++i) {
        ComPtr<IDXGIAdapter1> adapter;
        if (FAILED(factory->EnumAdapters1(i,&adapter))) break;
        for (UINT j=0;;++j) {
            ComPtr<IDXGIOutput> output;
            if (FAILED(adapter->EnumOutputs(j,&output))) break;
            ComPtr<IDXGIOutput6> output6;
            DXGI_OUTPUT_DESC1 desc{};
            if (SUCCEEDED(output.As(&output6)) && SUCCEEDED(output6->GetDesc1(&desc)) && desc.Monitor==monitor) {
                if (desc.ColorSpace==DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020) return adapter;
                return {};
            }
        }
    }
    return {};
}

struct Layer {
    std::shared_ptr<RecordingHud> pixels;
    std::unique_ptr<RecordingHudRenderer> renderer;
    std::shared_ptr<const RecordingHudImage> uploaded;
    ComPtr<ID3D11ShaderResourceView> view;
    int nits=kDefaultNits;
};

struct Surface {
    HWND hwnd=nullptr;
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    ComPtr<IDXGISwapChain3> swap;
    ComPtr<IDCompositionDevice> composition;
    ComPtr<IDCompositionTarget> target;
    ComPtr<IDCompositionVisual> visual;
    ComPtr<ID3D11VertexShader> vs;
    ComPtr<ID3D11PixelShader> ps;
    ComPtr<ID3D11Buffer> white;
    ComPtr<ID3D11SamplerState> sampler;
    ComPtr<ID3D11BlendState> blend;
    ComPtr<ID3D11RenderTargetView> color;
    UINT width=0,height=0;

    ~Surface() {
        if (hwnd) ShowWindow(hwnd,SW_HIDE);
        if (context) context->ClearState();
        if (target && composition) { target->SetRoot(nullptr); composition->Commit(); }
        if (hwnd) DestroyWindow(hwnd);
    }

    bool open(HWND owner,IDXGIAdapter1* adapter,UINT w,UINT h) {
        hwnd=createPassiveWindow(owner);
        if (!hwnd || FAILED(D3D11CreateDevice(adapter,D3D_DRIVER_TYPE_UNKNOWN,nullptr,D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                      nullptr,0,D3D11_SDK_VERSION,&device,nullptr,&context))) return false;
        ComPtr<IDXGIDevice> dxgi;
        ComPtr<IDXGIFactory2> factory;
        if (FAILED(device.As(&dxgi)) || FAILED(adapter->GetParent(IID_PPV_ARGS(&factory)))) return false;
        DXGI_SWAP_CHAIN_DESC1 desc{};
        desc.Width=w; desc.Height=h; desc.Format=kSurfaceFormat; desc.SampleDesc.Count=1;
        desc.BufferUsage=DXGI_USAGE_RENDER_TARGET_OUTPUT; desc.BufferCount=2;
        desc.SwapEffect=DXGI_SWAP_EFFECT_FLIP_SEQUENTIAL; desc.Scaling=DXGI_SCALING_STRETCH;
        desc.AlphaMode=DXGI_ALPHA_MODE_PREMULTIPLIED;
        ComPtr<IDXGISwapChain1> chain;
        if (FAILED(factory->CreateSwapChainForComposition(device.Get(),&desc,nullptr,&chain)) || FAILED(chain.As(&swap))
            || FAILED(DCompositionCreateDevice(dxgi.Get(),IID_PPV_ARGS(&composition)))
            || FAILED(composition->CreateTargetForHwnd(hwnd,TRUE,&target)) || FAILED(composition->CreateVisual(&visual))
            || FAILED(visual->SetContent(swap.Get())) || FAILED(target->SetRoot(visual.Get())) || FAILED(composition->Commit())) return false;
        ComPtr<ID3DBlob> vertex,pixel;
        if (FAILED(D3DCompile(kShader,sizeof(kShader)-1,nullptr,nullptr,nullptr,"vsMain","vs_5_0",0,0,&vertex,nullptr))
            || FAILED(D3DCompile(kShader,sizeof(kShader)-1,nullptr,nullptr,nullptr,"psMain","ps_5_0",0,0,&pixel,nullptr))
            || FAILED(device->CreateVertexShader(vertex->GetBufferPointer(),vertex->GetBufferSize(),nullptr,&vs))
            || FAILED(device->CreatePixelShader(pixel->GetBufferPointer(),pixel->GetBufferSize(),nullptr,&ps))) return false;
        D3D11_BUFFER_DESC buffer{}; buffer.ByteWidth=16; buffer.BindFlags=D3D11_BIND_CONSTANT_BUFFER;
        D3D11_SAMPLER_DESC sample{}; sample.Filter=D3D11_FILTER_MIN_MAG_MIP_LINEAR; sample.MaxLOD=D3D11_FLOAT32_MAX;
        sample.AddressU=sample.AddressV=sample.AddressW=D3D11_TEXTURE_ADDRESS_CLAMP;
        sample.ComparisonFunc=D3D11_COMPARISON_NEVER;
        D3D11_BLEND_DESC alpha{};
        auto& rt=alpha.RenderTarget[0]; rt.BlendEnable=TRUE;
        rt.SrcBlend=rt.SrcBlendAlpha=D3D11_BLEND_ONE;
        rt.DestBlend=rt.DestBlendAlpha=D3D11_BLEND_INV_SRC_ALPHA;
        rt.BlendOp=rt.BlendOpAlpha=D3D11_BLEND_OP_ADD; rt.RenderTargetWriteMask=D3D11_COLOR_WRITE_ENABLE_ALL;
        if (FAILED(device->CreateBuffer(&buffer,nullptr,&white)) || FAILED(device->CreateSamplerState(&sample,&sampler))
            || FAILED(device->CreateBlendState(&alpha,&blend))) return false;
        width=w; height=h;
        return acquire();
    }

    bool acquire() {
        UINT colorSupport=0;
        ComPtr<ID3D11Texture2D> buffer;
        return SUCCEEDED(swap->CheckColorSpaceSupport(kScRgb,&colorSupport))
            && (colorSupport&DXGI_SWAP_CHAIN_COLOR_SPACE_SUPPORT_FLAG_PRESENT)
            && SUCCEEDED(swap->SetColorSpace1(kScRgb)) && SUCCEEDED(swap->GetBuffer(0,IID_PPV_ARGS(&buffer)))
            && SUCCEEDED(device->CreateRenderTargetView(buffer.Get(),nullptr,&color));
    }

    bool resize(UINT w,UINT h) {
        if (w==width && h==height) return true;
        context->OMSetRenderTargets(0,nullptr,nullptr);
        color.Reset();
        if (FAILED(swap->ResizeBuffers(0,w,h,DXGI_FORMAT_UNKNOWN,0))) return false;
        width=w; height=h;
        return acquire();
    }

    bool setClip(HWND overlay, bool hasMask) {
        if (!hasMask) {
            if (!clipped_) return true;
            if (!SetWindowRgn(hwnd,nullptr,FALSE)) return false;
            DeleteObject(std::exchange(clipped_,nullptr));
            return true;
        }
        HRGN region=CreateRectRgn(0,0,0,0);
        if (!region) return false;
        const int kind=GetWindowRgn(overlay,region);
        if (kind==ERROR || kind==NULLREGION) { DeleteObject(region); return false; }
        if (clipped_ && EqualRgn(clipped_,region)) { DeleteObject(region); return true; }
        auto copy=CreateRectRgn(0,0,0,0);
        if (!copy || CombineRgn(copy,region,nullptr,RGN_COPY)==ERROR || !SetWindowRgn(hwnd,region,FALSE)) {
            if (copy) DeleteObject(copy);
            DeleteObject(region);
            return false;
        }
        if (clipped_) DeleteObject(clipped_);
        clipped_=copy;
        return true;
    }

    bool upload(Layer& layer,const std::shared_ptr<const RecordingHudImage>& image) {
        if (layer.uploaded==image) return true;
        if (!image) {
            layer.view.Reset(); layer.uploaded.reset();
            return true;
        }
        D3D11_TEXTURE2D_DESC pixels{};
        pixels.Width=UINT(image->extent>>32); pixels.Height=UINT(image->extent);
        pixels.MipLevels=pixels.ArraySize=1; pixels.Format=DXGI_FORMAT_R8G8B8A8_UNORM; pixels.SampleDesc.Count=1;
        pixels.Usage=D3D11_USAGE_DEFAULT; pixels.BindFlags=D3D11_BIND_SHADER_RESOURCE;
        if (!pixels.Width || !pixels.Height || image->rgba.size()!=size_t(pixels.Width)*pixels.Height*4) return false;
        ComPtr<ID3D11Resource> texture;
        if (layer.uploaded && layer.uploaded->extent==image->extent && layer.view) {
            layer.view->GetResource(&texture);
            context->UpdateSubresource(texture.Get(),0,nullptr,image->rgba.data(),pixels.Width*4,0);
        } else {
            const D3D11_SUBRESOURCE_DATA data{image->rgba.data(),pixels.Width*4,0};
            ComPtr<ID3D11Texture2D> allocated;
            if (FAILED(device->CreateTexture2D(&pixels,&data,&allocated))
                || FAILED(device->CreateShaderResourceView(allocated.Get(),nullptr,layer.view.ReleaseAndGetAddressOf()))) return false;
        }
        layer.uploaded=image;
        return true;
    }

    HRESULT present(const std::array<Layer,4>& layers,int mask) {
        constexpr float clear[4]{};
        context->ClearRenderTargetView(color.Get(),clear);
        context->OMSetRenderTargets(1,color.GetAddressOf(),nullptr);
        context->OMSetBlendState(blend.Get(),nullptr,0xFFFFFFFFu);
        const D3D11_VIEWPORT pane{0,0,float(width),float(height),0,1};
        context->RSSetViewports(1,&pane);
        context->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        context->VSSetShader(vs.Get(),nullptr,0);
        context->PSSetShader(ps.Get(),nullptr,0);
        context->PSSetSamplers(0,1,sampler.GetAddressOf());
        context->PSSetConstantBuffers(0,1,white.GetAddressOf());
        // Match the relative order of GameSub dialogue, music and police.
        for (const auto i : {1,2,0,3}) if ((mask & (1<<i)) && layers[size_t(i)].view) {
            const auto& layer=layers[size_t(i)];
            const std::array<float,4> level{float(layer.nits)/80.f,0,0,0};
            context->UpdateSubresource(white.Get(),0,nullptr,level.data(),0,0);
            context->PSSetShaderResources(0,1,layer.view.GetAddressOf());
            context->Draw(3,0);
        }
        ID3D11ShaderResourceView* empty=nullptr;
        context->PSSetShaderResources(0,1,&empty);
        return swap->Present(0,DXGI_PRESENT_DO_NOT_WAIT);
    }

    HRGN clipped_=nullptr;
};
} // namespace

struct GameSubHdrPreview::Impl {
    explicit Impl(std::function<void(int)> callback) : report(std::move(callback)) {
        timer.setTimerType(Qt::PreciseTimer);
        timer.setInterval(16);
        QObject::connect(&timer,&QTimer::timeout,&timer,[this]{tick();});
    }
    ~Impl() { timer.stop(); closeSurface(); }

    void announce(int mask) {
        if (mask==presentedMask) return;
        presentedMask=mask;
        report(mask);
    }
    void closeSurface() {
        if (surface && surface->clipped_) DeleteObject(std::exchange(surface->clipped_,nullptr));
        surface.reset();
        for (auto& layer:layers) { layer.uploaded.reset(); layer.view.Reset(); }
    }
    void fallback(bool error=false) {
        closeSurface();
        announce(0);
        if (error) {
            retry.start();
            log::warn("gamesub-hdr","scRGB preview unavailable; using SDR subtitles");
        }
    }
    void clearLayers() {
        for (auto& layer:layers) { layer.renderer.reset(); layer.pixels.reset(); }
    }
    void tick() {
        if (!overlay || !overlay->isVisible() || !selected) return fallback();
        const auto owner=reinterpret_cast<HWND>(overlay->winId());
        RECT bounds{};
        if (!owner || !GetWindowRect(owner,&bounds)) return fallback();
        const auto current=MonitorFromWindow(owner,MONITOR_DEFAULTTONULL);
        const bool moved=current!=monitor;
        if (moved || !monitorCheck.isValid() || monitorCheck.elapsed()>=750) {
            if (moved) { fallback(); retry.invalidate(); }
            monitor=current; adapter=hdrAdapter(monitor); monitorCheck.start();
        }
        if (!adapter) return fallback();
        if (retry.isValid() && retry.elapsed()<2000) return;
        const int w=overlay->width(), h=overlay->height();
        const LONG screenW=bounds.right-bounds.left,screenH=bounds.bottom-bounds.top;
        if (w<1 || h<1 || w>4096 || h>4096 || screenW<1 || screenH<1) return fallback();
        const auto extent=RecordingHud::pack(uint32_t(w),uint32_t(h));
        std::array<std::shared_ptr<const RecordingHudImage>,4> frames;
        int ready=0;
        for (size_t i=0;i<layers.size();++i) {
            auto& layer=layers[i];
            const int bit=1<<i;
            if (!(selected & bit)) continue;
            if (!layer.renderer) {
                layer.pixels=std::make_shared<RecordingHud>();
                layer.renderer=std::make_unique<RecordingHudRenderer>(layer.pixels,source,true);
            }
            if (layer.pixels->failed.load()) continue;
            layer.pixels->extent.store(extent);
            auto filtered=scene;
            filtered.insert(QStringLiteral("paintMask"),bit);
            layer.renderer->setState(filtered);
            layer.renderer->tick();
            frames[i]=layer.pixels->snapshot();
            if (frames[i] && frames[i]->extent==extent) ready|=bit;
            else frames[i].reset();
        }
        if (!ready) {
            if (surface) ShowWindow(surface->hwnd,SW_HIDE);
            announce(0);
            return;
        }
        bool dirty=paintDirty || lastDraw!=ready || !surface;
        if (surface && (!IsWindow(surface->hwnd) || GetWindow(surface->hwnd,GW_OWNER)!=owner)) {
            fallback(); dirty=true;
        }
        if (!surface) {
            surface=std::make_unique<Surface>();
            if (!surface->open(owner,adapter.Get(),UINT(screenW),UINT(screenH))) return fallback(true);
        }
        if (surface->width!=UINT(screenW) || surface->height!=UINT(screenH)) {
            // The old present no longer covers the new extent.
            ShowWindow(surface->hwnd,SW_HIDE);
            announce(0);
            if (!surface->resize(UINT(screenW),UINT(screenH))) return fallback(true);
            dirty=true;
        }
        if (!SetWindowPos(surface->hwnd,nullptr,bounds.left,bounds.top,screenW,screenH,SWP_NOZORDER|SWP_NOACTIVATE)
            || !surface->setClip(owner,!overlay->mask().isEmpty())) return fallback(true);
        for (size_t i=0;i<layers.size();++i) {
            dirty=dirty || layers[i].uploaded!=frames[i];
            if (!surface->upload(layers[i],frames[i])) return fallback(true);
        }
        if (dirty || !IsWindowVisible(surface->hwnd)) {
            const auto hr=surface->present(layers,ready);
            if (hr==DXGI_ERROR_WAS_STILL_DRAWING) { paintDirty=true; return; }
            if (hr!=S_OK) return fallback(true);
            ShowWindow(surface->hwnd,SW_SHOWNOACTIVATE);
            if (!IsWindowVisible(surface->hwnd)) return fallback(true);
            lastDraw=ready;
            paintDirty=false;
            announce(ready);
        }
    }
    QTimer timer;
    QElapsedTimer monitorCheck,retry;
    HMONITOR monitor=nullptr;
    QPointer<QWindow> overlay;
    QUrl source;
    QVariantMap scene;
    std::array<Layer,4> layers;
    std::unique_ptr<Surface> surface;
    ComPtr<IDXGIAdapter1> adapter;
    std::function<void(int)> report;
    int selected=0,presentedMask=0,lastDraw=0;
    bool paintDirty=false;
};

GameSubHdrPreview::GameSubHdrPreview(std::function<void(int)> callback) : d_(std::make_unique<Impl>(std::move(callback))) {}
GameSubHdrPreview::~GameSubHdrPreview()=default;

void GameSubHdrPreview::setState(QWindow* overlay,QUrl source,const QVariantMap& scene,const QVariantMap& settings) {
    auto& d=*d_;
    int selected=0;
    if (overlay && scene.value(QStringLiteral("active")).toBool() && settings.value(QStringLiteral("enabled")).toBool() && source.isLocalFile()) {
        for (size_t i=0;i<kChannels.size();++i) {
            const auto config=settings.value(QString::fromLatin1(kChannels[i])).toMap();
            if (!config.value(QStringLiteral("enabled")).toBool()) continue;
            selected|=1<<i;
            const int nits=std::clamp(config.value(QStringLiteral("nits"),kDefaultNits).toInt(),100,600);
            if (d.layers[i].nits!=nits) { d.layers[i].nits=nits; d.paintDirty=true; }
        }
    }
    const bool sourceChanged=d.overlay!=overlay || d.source!=source;
    if (sourceChanged || !selected) {
        d.timer.stop(); d.fallback(); d.clearLayers(); d.retry.invalidate();
    }
    if (selected!=d.selected) {
        d.fallback();
        for (size_t i=0;i<kChannels.size();++i) if (!(selected & (1<<i))) {
            d.layers[i].renderer.reset(); d.layers[i].pixels.reset();
        }
    }
    d.overlay=overlay; d.source=std::move(source); d.scene=scene; d.selected=selected;
    if (selected && !d.timer.isActive()) d.timer.start();
}
} // namespace veyra::ui
