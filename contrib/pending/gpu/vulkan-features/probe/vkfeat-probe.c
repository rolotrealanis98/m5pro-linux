// vkfeat-probe: headless pass/fail probes for the Vulkan features the J716s work targets.
//   vkfeat-probe [-d SUBSTR] [-s SHADERDIR] [mesh|meshonly|rq|rtp|cmat|all]
// Each test makes its own device and prints "PASS|FAIL|SKIP <test>: <detail>". Exit status is the number of FAILs.
// Mesh: (task+)mesh+fragment draw of a fullscreen triangle into a 64x64 image, center pixel checked.
// rq / rtp: one-triangle BLAS+TLAS, four rays (3 hits at t=2, prim 0; 1 miss) from a compute ray query / a ray tracing pipeline.
// cmat: first f16*f16->f32 subgroup cooperative-matrix shape, identity(A) * B == B.
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

static PFN_vkGetInstanceProcAddr gipa;
static VkInstance inst;
static VkPhysicalDevice pd;
static VkDevice dev;
static VkQueue queue;
static uint32_t qfam;
static VkPhysicalDeviceMemoryProperties memprops;
static const char *shader_dir = "shaders";
static const char *want_dev = NULL;
static int nfail = 0;

#define IP(name) PFN_##name name = (PFN_##name)gipa(inst, #name)
#define DP(name) PFN_##name name = (PFN_##name)vkGetDeviceProcAddr(dev, #name)
static PFN_vkGetDeviceProcAddr vkGetDeviceProcAddr;

#define VK(x) do { VkResult r_ = (x); if (r_ != VK_SUCCESS) { printf("FAIL %s: %s = %d\n", cur_test, #x, r_); nfail++; return; } } while (0)
static const char *cur_test = "";

static void result(int ok, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
#include <stdarg.h>
static void result(int ok, const char *fmt, ...)
{
   char buf[512]; va_list ap; va_start(ap, fmt); vsnprintf(buf, sizeof buf, fmt, ap); va_end(ap);
   printf("%s %s: %s\n", ok ? "PASS" : "FAIL", cur_test, buf);
   if (!ok) nfail++;
}
static void skip(const char *why) { printf("SKIP %s: %s\n", cur_test, why); }

static int has_ext(const char *name)
{
   uint32_t n = 0; PFN_vkEnumerateDeviceExtensionProperties f = (PFN_vkEnumerateDeviceExtensionProperties)gipa(inst, "vkEnumerateDeviceExtensionProperties");
   f(pd, NULL, &n, NULL);
   VkExtensionProperties *p = calloc(n, sizeof *p); f(pd, NULL, &n, p);
   int found = 0; for (uint32_t i = 0; i < n; i++) if (!strcmp(p[i].extensionName, name)) found = 1;
   free(p); return found;
}

static uint8_t *load_spv(const char *name, size_t *size)
{
   char path[512]; snprintf(path, sizeof path, "%s/%s.spv", shader_dir, name);
   FILE *f = fopen(path, "rb"); if (!f) { fprintf(stderr, "cannot open %s\n", path); return NULL; }
   fseek(f, 0, SEEK_END); *size = ftell(f); fseek(f, 0, SEEK_SET);
   uint8_t *b = malloc(*size); if (fread(b, 1, *size, f) != *size) { fclose(f); free(b); return NULL; } fclose(f); return b;
}

static VkShaderModule mkshader(const char *name)
{
   size_t sz; uint8_t *code = load_spv(name, &sz); if (!code) return VK_NULL_HANDLE;
   PFN_vkCreateShaderModule f = (PFN_vkCreateShaderModule)vkGetDeviceProcAddr(dev, "vkCreateShaderModule");
   VkShaderModuleCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO, .codeSize = sz, .pCode = (uint32_t *)code};
   VkShaderModule m = VK_NULL_HANDLE; f(dev, &ci, NULL, &m); free(code); return m;
}

static int memtype(uint32_t bits, VkMemoryPropertyFlags want)
{
   for (uint32_t i = 0; i < memprops.memoryTypeCount; i++)
      if ((bits & (1u << i)) && (memprops.memoryTypes[i].propertyFlags & want) == want) return i;
   return -1;
}

struct buf { VkBuffer b; VkDeviceMemory m; void *map; VkDeviceAddress addr; VkDeviceSize size; };
static int mkbuf(struct buf *o, VkDeviceSize size, VkBufferUsageFlags usage)
{
   PFN_vkCreateBuffer cb = (PFN_vkCreateBuffer)vkGetDeviceProcAddr(dev, "vkCreateBuffer");
   PFN_vkGetBufferMemoryRequirements gr = (PFN_vkGetBufferMemoryRequirements)vkGetDeviceProcAddr(dev, "vkGetBufferMemoryRequirements");
   PFN_vkAllocateMemory am = (PFN_vkAllocateMemory)vkGetDeviceProcAddr(dev, "vkAllocateMemory");
   PFN_vkBindBufferMemory bm = (PFN_vkBindBufferMemory)vkGetDeviceProcAddr(dev, "vkBindBufferMemory");
   PFN_vkMapMemory mm = (PFN_vkMapMemory)vkGetDeviceProcAddr(dev, "vkMapMemory");
   PFN_vkGetBufferDeviceAddress ga = (PFN_vkGetBufferDeviceAddress)vkGetDeviceProcAddr(dev, "vkGetBufferDeviceAddress");
   VkBufferCreateInfo bi = {.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = size, .usage = usage | VK_BUFFER_USAGE_SHADER_DEVICE_ADDRESS_BIT};
   if (cb(dev, &bi, NULL, &o->b)) return -1;
   VkMemoryRequirements mr; gr(dev, o->b, &mr);
   int t = memtype(mr.memoryTypeBits, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
   if (t < 0) return -1;
   VkMemoryAllocateFlagsInfo fi = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_FLAGS_INFO, .flags = VK_MEMORY_ALLOCATE_DEVICE_ADDRESS_BIT};
   VkMemoryAllocateInfo ai = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, .pNext = &fi, .allocationSize = mr.size, .memoryTypeIndex = t};
   if (am(dev, &ai, NULL, &o->m) || bm(dev, o->b, o->m, 0) || mm(dev, o->m, 0, VK_WHOLE_SIZE, 0, &o->map)) return -1;
   VkBufferDeviceAddressInfo di = {.sType = VK_STRUCTURE_TYPE_BUFFER_DEVICE_ADDRESS_INFO, .buffer = o->b};
   o->addr = ga(dev, &di); o->size = size; memset(o->map, 0, size); return 0;
}

// Instance + physical device (once). Returns 0 on success.
static int init_instance(void)
{
   void *lib = dlopen("libvulkan.so.1", RTLD_NOW); if (!lib) { puts("FAIL init: no libvulkan.so.1"); return -1; }
   gipa = (PFN_vkGetInstanceProcAddr)dlsym(lib, "vkGetInstanceProcAddr");
   PFN_vkCreateInstance ci = (PFN_vkCreateInstance)gipa(NULL, "vkCreateInstance");
   VkApplicationInfo ai = {.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO, .pApplicationName = "vkfeat-probe", .apiVersion = VK_API_VERSION_1_3};
   VkInstanceCreateInfo ii = {.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, .pApplicationInfo = &ai};
   if (ci(&ii, NULL, &inst)) { puts("FAIL init: vkCreateInstance"); return -1; }
   PFN_vkEnumeratePhysicalDevices ep = (PFN_vkEnumeratePhysicalDevices)gipa(inst, "vkEnumeratePhysicalDevices");
   PFN_vkGetPhysicalDeviceProperties gp = (PFN_vkGetPhysicalDeviceProperties)gipa(inst, "vkGetPhysicalDeviceProperties");
   uint32_t n = 0; ep(inst, &n, NULL); VkPhysicalDevice *ds = calloc(n ? n : 1, sizeof *ds); ep(inst, &n, ds);
   for (uint32_t i = 0; i < n; i++) {
      VkPhysicalDeviceProperties p; gp(ds[i], &p);
      printf("device %u: %s (api %u.%u.%u)\n", i, p.deviceName, VK_VERSION_MAJOR(p.apiVersion), VK_VERSION_MINOR(p.apiVersion), VK_VERSION_PATCH(p.apiVersion));
      if (!pd && (!want_dev || strstr(p.deviceName, want_dev))) pd = ds[i];
   }
   if (!pd) { puts("FAIL init: no matching device"); return -1; }
   PFN_vkGetPhysicalDeviceMemoryProperties gm = (PFN_vkGetPhysicalDeviceMemoryProperties)gipa(inst, "vkGetPhysicalDeviceMemoryProperties");
   gm(pd, &memprops);
   PFN_vkGetPhysicalDeviceQueueFamilyProperties gq = (PFN_vkGetPhysicalDeviceQueueFamilyProperties)gipa(inst, "vkGetPhysicalDeviceQueueFamilyProperties");
   uint32_t qn = 0; gq(pd, &qn, NULL); VkQueueFamilyProperties *qp = calloc(qn, sizeof *qp); gq(pd, &qn, qp);
   for (uint32_t i = 0; i < qn; i++) if ((qp[i].queueFlags & (VK_QUEUE_GRAPHICS_BIT | VK_QUEUE_COMPUTE_BIT)) == (VK_QUEUE_GRAPHICS_BIT | VK_QUEUE_COMPUTE_BIT)) { qfam = i; break; }
   vkGetDeviceProcAddr = (PFN_vkGetDeviceProcAddr)gipa(inst, "vkGetDeviceProcAddr");
   return 0;
}

static int make_device(const char **exts, uint32_t next, void *pnext)
{
   for (uint32_t i = 0; i < next; i++) if (!has_ext(exts[i])) { char m[128]; snprintf(m, sizeof m, "missing %s", exts[i]); skip(m); return -1; }
   float prio = 1.0f;
   VkDeviceQueueCreateInfo qi = {.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO, .queueFamilyIndex = qfam, .queueCount = 1, .pQueuePriorities = &prio};
   VkDeviceCreateInfo di = {.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO, .pNext = pnext, .queueCreateInfoCount = 1, .pQueueCreateInfos = &qi, .enabledExtensionCount = next, .ppEnabledExtensionNames = exts};
   PFN_vkCreateDevice cd = (PFN_vkCreateDevice)gipa(inst, "vkCreateDevice");
   VkResult r = cd(pd, &di, NULL, &dev);
   if (r) { printf("FAIL %s: vkCreateDevice = %d\n", cur_test, r); nfail++; return -1; }
   PFN_vkGetDeviceQueue gq = (PFN_vkGetDeviceQueue)vkGetDeviceProcAddr(dev, "vkGetDeviceQueue"); gq(dev, qfam, 0, &queue);
   return 0;
}

static void destroy_device(void)
{
   if (!dev) return;
   ((PFN_vkDeviceWaitIdle)vkGetDeviceProcAddr(dev, "vkDeviceWaitIdle"))(dev);
   ((PFN_vkDestroyDevice)vkGetDeviceProcAddr(dev, "vkDestroyDevice"))(dev, NULL); dev = VK_NULL_HANDLE;
}

struct cmd { VkCommandPool pool; VkCommandBuffer cb; };
static int begin_cmd(struct cmd *c)
{
   PFN_vkCreateCommandPool cp = (PFN_vkCreateCommandPool)vkGetDeviceProcAddr(dev, "vkCreateCommandPool");
   PFN_vkAllocateCommandBuffers ab = (PFN_vkAllocateCommandBuffers)vkGetDeviceProcAddr(dev, "vkAllocateCommandBuffers");
   PFN_vkBeginCommandBuffer bc = (PFN_vkBeginCommandBuffer)vkGetDeviceProcAddr(dev, "vkBeginCommandBuffer");
   VkCommandPoolCreateInfo pi = {.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO, .queueFamilyIndex = qfam};
   if (cp(dev, &pi, NULL, &c->pool)) return -1;
   VkCommandBufferAllocateInfo ai = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, .commandPool = c->pool, .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = 1};
   if (ab(dev, &ai, &c->cb)) return -1;
   VkCommandBufferBeginInfo bi = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO, .flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
   return bc(c->cb, &bi);
}
// End, submit, wait (10 s). Returns VkResult.
static VkResult submit_wait(struct cmd *c)
{
   ((PFN_vkEndCommandBuffer)vkGetDeviceProcAddr(dev, "vkEndCommandBuffer"))(c->cb);
   VkFenceCreateInfo fi = {.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO}; VkFence f;
   ((PFN_vkCreateFence)vkGetDeviceProcAddr(dev, "vkCreateFence"))(dev, &fi, NULL, &f);
   VkSubmitInfo si = {.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO, .commandBufferCount = 1, .pCommandBuffers = &c->cb};
   VkResult r = ((PFN_vkQueueSubmit)vkGetDeviceProcAddr(dev, "vkQueueSubmit"))(queue, 1, &si, f);
   if (r) return r;
   return ((PFN_vkWaitForFences)vkGetDeviceProcAddr(dev, "vkWaitForFences"))(dev, 1, &f, VK_TRUE, 10000000000ull);
}

// ---------------------------------------------------------------- mesh
static void test_mesh(int use_task)
{
   cur_test = use_task ? "mesh+task" : "mesh-only";
   const char *exts[] = {"VK_EXT_mesh_shader"};
   VkPhysicalDeviceMeshShaderFeaturesEXT mf = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MESH_SHADER_FEATURES_EXT};
   VkPhysicalDeviceFeatures2 f2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, .pNext = &mf};
   if (!has_ext(exts[0])) { skip("VK_EXT_mesh_shader not exposed"); return; }
   ((PFN_vkGetPhysicalDeviceFeatures2)gipa(inst, "vkGetPhysicalDeviceFeatures2"))(pd, &f2);
   printf("  meshShader=%u taskShader=%u\n", mf.meshShader, mf.taskShader);
   if (!mf.meshShader || (use_task && !mf.taskShader)) { skip(use_task ? "task shader feature off" : "mesh shader feature off"); return; }
   VkPhysicalDeviceVulkan13Features v13 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_3_FEATURES, .dynamicRendering = VK_TRUE, .synchronization2 = VK_TRUE};
   VkPhysicalDeviceMeshShaderFeaturesEXT en = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MESH_SHADER_FEATURES_EXT, .pNext = &v13, .meshShader = VK_TRUE, .taskShader = use_task};
   VkPhysicalDeviceFeatures2 e2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, .pNext = &en};
   if (make_device(exts, 1, &e2)) return;

   const uint32_t W = 64, H = 64;
   DP(vkCreateImage); DP(vkGetImageMemoryRequirements); DP(vkAllocateMemory); DP(vkBindImageMemory); DP(vkCreateImageView);
   DP(vkCreatePipelineLayout); DP(vkCreateGraphicsPipelines); DP(vkCmdBindPipeline); DP(vkCmdSetViewport); DP(vkCmdSetScissor);
   DP(vkCmdBeginRendering); DP(vkCmdEndRendering); DP(vkCmdPipelineBarrier2); DP(vkCmdCopyImageToBuffer); DP(vkCmdDrawMeshTasksEXT);
   VkImageCreateInfo ic = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D, .format = VK_FORMAT_R8G8B8A8_UNORM,
      .extent = {W, H, 1}, .mipLevels = 1, .arrayLayers = 1, .samples = VK_SAMPLE_COUNT_1_BIT, .tiling = VK_IMAGE_TILING_OPTIMAL,
      .usage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT, .initialLayout = VK_IMAGE_LAYOUT_UNDEFINED};
   VkImage img; VK(vkCreateImage(dev, &ic, NULL, &img));
   VkMemoryRequirements mr; vkGetImageMemoryRequirements(dev, img, &mr);
   int t = memtype(mr.memoryTypeBits, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT); if (t < 0) t = memtype(mr.memoryTypeBits, 0);
   VkMemoryAllocateInfo ma = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, .allocationSize = mr.size, .memoryTypeIndex = t}; VkDeviceMemory im;
   VK(vkAllocateMemory(dev, &ma, NULL, &im)); VK(vkBindImageMemory(dev, img, im, 0));
   VkImageViewCreateInfo vi = {.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO, .image = img, .viewType = VK_IMAGE_VIEW_TYPE_2D, .format = ic.format,
      .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}}; VkImageView view; VK(vkCreateImageView(dev, &vi, NULL, &view));
   struct buf rb; if (mkbuf(&rb, W * H * 4, VK_BUFFER_USAGE_TRANSFER_DST_BIT)) { result(0, "buffer alloc"); return; }

   VkShaderModule sm = mkshader(use_task ? "mesh_task" : "mesh_only"), sf = mkshader("frag"), st = use_task ? mkshader("task") : VK_NULL_HANDLE;
   if (!sm || !sf || (use_task && !st)) { result(0, "shader load (run from the probe dir or pass -s)"); return; }
   VkPipelineShaderStageCreateInfo stages[3]; uint32_t ns = 0;
   if (use_task) stages[ns++] = (VkPipelineShaderStageCreateInfo){.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, .stage = VK_SHADER_STAGE_TASK_BIT_EXT, .module = st, .pName = "main"};
   stages[ns++] = (VkPipelineShaderStageCreateInfo){.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, .stage = VK_SHADER_STAGE_MESH_BIT_EXT, .module = sm, .pName = "main"};
   stages[ns++] = (VkPipelineShaderStageCreateInfo){.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, .stage = VK_SHADER_STAGE_FRAGMENT_BIT, .module = sf, .pName = "main"};
   VkPipelineLayoutCreateInfo pl = {.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO}; VkPipelineLayout layout; VK(vkCreatePipelineLayout(dev, &pl, NULL, &layout));
   VkPipelineViewportStateCreateInfo vp = {.sType = VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO, .viewportCount = 1, .scissorCount = 1};
   VkPipelineRasterizationStateCreateInfo rs = {.sType = VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO, .polygonMode = VK_POLYGON_MODE_FILL, .cullMode = VK_CULL_MODE_NONE, .frontFace = VK_FRONT_FACE_COUNTER_CLOCKWISE, .lineWidth = 1.0f};
   VkPipelineMultisampleStateCreateInfo ms = {.sType = VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO, .rasterizationSamples = VK_SAMPLE_COUNT_1_BIT};
   VkPipelineColorBlendAttachmentState cba = {.colorWriteMask = 0xF};
   VkPipelineColorBlendStateCreateInfo cb = {.sType = VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO, .attachmentCount = 1, .pAttachments = &cba};
   VkDynamicState dyn[] = {VK_DYNAMIC_STATE_VIEWPORT, VK_DYNAMIC_STATE_SCISSOR};
   VkPipelineDynamicStateCreateInfo ds = {.sType = VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO, .dynamicStateCount = 2, .pDynamicStates = dyn};
   VkFormat cf = ic.format; VkPipelineRenderingCreateInfo ri = {.sType = VK_STRUCTURE_TYPE_PIPELINE_RENDERING_CREATE_INFO, .colorAttachmentCount = 1, .pColorAttachmentFormats = &cf};
   VkGraphicsPipelineCreateInfo gi = {.sType = VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO, .pNext = &ri, .stageCount = ns, .pStages = stages, .pViewportState = &vp,
      .pRasterizationState = &rs, .pMultisampleState = &ms, .pColorBlendState = &cb, .pDynamicState = &ds, .layout = layout};
   VkPipeline pipe; VK(vkCreateGraphicsPipelines(dev, VK_NULL_HANDLE, 1, &gi, NULL, &pipe));

   struct cmd c; if (begin_cmd(&c)) { result(0, "cmd begin"); return; }
   VkImageMemoryBarrier2 b1 = {.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2, .dstStageMask = VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT, .dstAccessMask = VK_ACCESS_2_COLOR_ATTACHMENT_WRITE_BIT,
      .oldLayout = VK_IMAGE_LAYOUT_UNDEFINED, .newLayout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, .image = img, .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}, .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED};
   VkDependencyInfo d1 = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .imageMemoryBarrierCount = 1, .pImageMemoryBarriers = &b1}; vkCmdPipelineBarrier2(c.cb, &d1);
   VkRenderingAttachmentInfo ca = {.sType = VK_STRUCTURE_TYPE_RENDERING_ATTACHMENT_INFO, .imageView = view, .imageLayout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, .loadOp = VK_ATTACHMENT_LOAD_OP_CLEAR, .storeOp = VK_ATTACHMENT_STORE_OP_STORE, .clearValue = {.color = {{0, 0, 0, 0}}}};
   VkRenderingInfo rn = {.sType = VK_STRUCTURE_TYPE_RENDERING_INFO, .renderArea = {{0, 0}, {W, H}}, .layerCount = 1, .colorAttachmentCount = 1, .pColorAttachments = &ca};
   vkCmdBeginRendering(c.cb, &rn); vkCmdBindPipeline(c.cb, VK_PIPELINE_BIND_POINT_GRAPHICS, pipe);
   VkViewport v = {0, 0, W, H, 0, 1}; VkRect2D sc = {{0, 0}, {W, H}}; vkCmdSetViewport(c.cb, 0, 1, &v); vkCmdSetScissor(c.cb, 0, 1, &sc);
   vkCmdDrawMeshTasksEXT(c.cb, 1, 1, 1); vkCmdEndRendering(c.cb);
   VkImageMemoryBarrier2 b2 = b1; b2.srcStageMask = VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT; b2.srcAccessMask = VK_ACCESS_2_COLOR_ATTACHMENT_WRITE_BIT;
   b2.dstStageMask = VK_PIPELINE_STAGE_2_COPY_BIT; b2.dstAccessMask = VK_ACCESS_2_TRANSFER_READ_BIT; b2.oldLayout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL; b2.newLayout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
   VkDependencyInfo d2 = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .imageMemoryBarrierCount = 1, .pImageMemoryBarriers = &b2}; vkCmdPipelineBarrier2(c.cb, &d2);
   VkBufferImageCopy bc = {.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}, .imageExtent = {W, H, 1}}; vkCmdCopyImageToBuffer(c.cb, img, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, rb.b, 1, &bc);
   VkResult r = submit_wait(&c); if (r) { result(0, "submit/wait = %d", r); return; }
   const uint8_t *px = rb.map; int bad = 0; uint8_t want[4] = {64, 128, 191, 255};
   const uint32_t probe[][2] = {{32, 32}, {1, 1}, {62, 62}, {1, 62}, {62, 1}};
   for (unsigned i = 0; i < 5; i++) { const uint8_t *p = px + (probe[i][1] * W + probe[i][0]) * 4; for (int k = 0; k < 4; k++) if (abs((int)p[k] - want[k]) > 1) bad++; }
   const uint8_t *p = px + (32 * W + 32) * 4;
   if (bad) result(0, "pixels differ from %u,%u,%u,%u (center %u,%u,%u,%u, %d bad channels)", want[0], want[1], want[2], want[3], p[0], p[1], p[2], p[3], bad);
   else result(1, "fullscreen triangle %ux%u, 5 pixels = %u,%u,%u,%u", W, H, want[0], want[1], want[2], want[3]);
   destroy_device();
}

// ---------------------------------------------------------------- ray tracing (shared AS build)
static const float tri[9] = {-1, -1, 0, 1, -1, 0, 0, 1, 0};
static const float expect_t = 2.0f;
static const int expect_hit[4] = {1, 1, 0, 1};

struct rt_ctx { struct buf vb, blasb, tlasb, scratch, inst, out; VkAccelerationStructureKHR blas, tlas; VkDescriptorSetLayout dsl; VkPipelineLayout pl; VkDescriptorSet set; PFN_vkGetAccelerationStructureDeviceAddressKHR gasa; };

static int build_as(struct rt_ctx *x, VkPhysicalDeviceAccelerationStructurePropertiesKHR *ap)
{
   DP(vkCreateAccelerationStructureKHR); DP(vkGetAccelerationStructureBuildSizesKHR); DP(vkCmdBuildAccelerationStructuresKHR); DP(vkGetAccelerationStructureDeviceAddressKHR); DP(vkCmdPipelineBarrier);
   x->gasa = vkGetAccelerationStructureDeviceAddressKHR;
   VkBufferUsageFlags asin = VK_BUFFER_USAGE_ACCELERATION_STRUCTURE_BUILD_INPUT_READ_ONLY_BIT_KHR;
   if (mkbuf(&x->vb, sizeof tri, asin) || mkbuf(&x->inst, sizeof(VkAccelerationStructureInstanceKHR), asin) || mkbuf(&x->out, 4 * 16, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT)) return -1;
   memcpy(x->vb.map, tri, sizeof tri);
   VkAccelerationStructureGeometryKHR g = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_GEOMETRY_KHR, .geometryType = VK_GEOMETRY_TYPE_TRIANGLES_KHR, .flags = VK_GEOMETRY_OPAQUE_BIT_KHR,
      .geometry.triangles = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_GEOMETRY_TRIANGLES_DATA_KHR, .vertexFormat = VK_FORMAT_R32G32B32_SFLOAT, .vertexData.deviceAddress = x->vb.addr, .vertexStride = 12, .maxVertex = 2, .indexType = VK_INDEX_TYPE_NONE_KHR}};
   VkAccelerationStructureBuildGeometryInfoKHR bi = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_BUILD_GEOMETRY_INFO_KHR, .type = VK_ACCELERATION_STRUCTURE_TYPE_BOTTOM_LEVEL_KHR, .mode = VK_BUILD_ACCELERATION_STRUCTURE_MODE_BUILD_KHR, .geometryCount = 1, .pGeometries = &g};
   uint32_t prims = 1; VkAccelerationStructureBuildSizesInfoKHR bs = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_BUILD_SIZES_INFO_KHR};
   vkGetAccelerationStructureBuildSizesKHR(dev, VK_ACCELERATION_STRUCTURE_BUILD_TYPE_DEVICE_KHR, &bi, &prims, &bs);
   if (mkbuf(&x->blasb, bs.accelerationStructureSize, VK_BUFFER_USAGE_ACCELERATION_STRUCTURE_STORAGE_BIT_KHR)) return -1;
   VkAccelerationStructureCreateInfoKHR ci = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_CREATE_INFO_KHR, .buffer = x->blasb.b, .size = bs.accelerationStructureSize, .type = VK_ACCELERATION_STRUCTURE_TYPE_BOTTOM_LEVEL_KHR};
   if (vkCreateAccelerationStructureKHR(dev, &ci, NULL, &x->blas)) return -1;
   VkAccelerationStructureBuildSizesInfoKHR bs2 = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_BUILD_SIZES_INFO_KHR};
   // TLAS sizes
   VkAccelerationStructureGeometryKHR tg = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_GEOMETRY_KHR, .geometryType = VK_GEOMETRY_TYPE_INSTANCES_KHR, .flags = VK_GEOMETRY_OPAQUE_BIT_KHR,
      .geometry.instances = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_GEOMETRY_INSTANCES_DATA_KHR, .data.deviceAddress = x->inst.addr}};
   VkAccelerationStructureBuildGeometryInfoKHR tbi = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_BUILD_GEOMETRY_INFO_KHR, .type = VK_ACCELERATION_STRUCTURE_TYPE_TOP_LEVEL_KHR, .mode = VK_BUILD_ACCELERATION_STRUCTURE_MODE_BUILD_KHR, .geometryCount = 1, .pGeometries = &tg};
   vkGetAccelerationStructureBuildSizesKHR(dev, VK_ACCELERATION_STRUCTURE_BUILD_TYPE_DEVICE_KHR, &tbi, &prims, &bs2);
   if (mkbuf(&x->tlasb, bs2.accelerationStructureSize, VK_BUFFER_USAGE_ACCELERATION_STRUCTURE_STORAGE_BIT_KHR)) return -1;
   VkAccelerationStructureCreateInfoKHR tci = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_CREATE_INFO_KHR, .buffer = x->tlasb.b, .size = bs2.accelerationStructureSize, .type = VK_ACCELERATION_STRUCTURE_TYPE_TOP_LEVEL_KHR};
   if (vkCreateAccelerationStructureKHR(dev, &tci, NULL, &x->tlas)) return -1;
   VkDeviceSize ssz = (bs.buildScratchSize > bs2.buildScratchSize ? bs.buildScratchSize : bs2.buildScratchSize);
   uint32_t al = ap->minAccelerationStructureScratchOffsetAlignment ? ap->minAccelerationStructureScratchOffsetAlignment : 256;
   if (mkbuf(&x->scratch, ssz + al, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT)) return -1;
   VkDeviceAddress sa = (x->scratch.addr + al - 1) / al * al;
   VkAccelerationStructureDeviceAddressInfoKHR da = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_DEVICE_ADDRESS_INFO_KHR, .accelerationStructure = x->blas};
   VkAccelerationStructureInstanceKHR in = {.transform = {{{1, 0, 0, 0}, {0, 1, 0, 0}, {0, 0, 1, 0}}}, .mask = 0xFF, .flags = VK_GEOMETRY_INSTANCE_TRIANGLE_FACING_CULL_DISABLE_BIT_KHR, .accelerationStructureReference = vkGetAccelerationStructureDeviceAddressKHR(dev, &da)};
   memcpy(x->inst.map, &in, sizeof in);
   bi.dstAccelerationStructure = x->blas; bi.scratchData.deviceAddress = sa; tbi.dstAccelerationStructure = x->tlas; tbi.scratchData.deviceAddress = sa;
   VkAccelerationStructureBuildRangeInfoKHR range = {.primitiveCount = 1}; const VkAccelerationStructureBuildRangeInfoKHR *pr = &range;
   struct cmd c; if (begin_cmd(&c)) return -1;
   vkCmdBuildAccelerationStructuresKHR(c.cb, 1, &bi, &pr);
   VkMemoryBarrier mb = {.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER, .srcAccessMask = VK_ACCESS_ACCELERATION_STRUCTURE_WRITE_BIT_KHR, .dstAccessMask = VK_ACCESS_ACCELERATION_STRUCTURE_READ_BIT_KHR | VK_ACCESS_ACCELERATION_STRUCTURE_WRITE_BIT_KHR};
   vkCmdPipelineBarrier(c.cb, VK_PIPELINE_STAGE_ACCELERATION_STRUCTURE_BUILD_BIT_KHR, VK_PIPELINE_STAGE_ACCELERATION_STRUCTURE_BUILD_BIT_KHR, 0, 1, &mb, 0, NULL, 0, NULL);
   vkCmdBuildAccelerationStructuresKHR(c.cb, 1, &tbi, &pr);
   VkResult r = submit_wait(&c); if (r) { printf("  AS build submit/wait = %d\n", r); return -1; }
   return 0;
}

static int make_rt_set(struct rt_ctx *x, VkShaderStageFlags stages)
{
   DP(vkCreateDescriptorSetLayout); DP(vkCreatePipelineLayout); DP(vkCreateDescriptorPool); DP(vkAllocateDescriptorSets); DP(vkUpdateDescriptorSets);
   VkDescriptorSetLayoutBinding b[2] = {{0, VK_DESCRIPTOR_TYPE_ACCELERATION_STRUCTURE_KHR, 1, stages}, {1, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, stages}};
   VkDescriptorSetLayoutCreateInfo li = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO, .bindingCount = 2, .pBindings = b};
   if (vkCreateDescriptorSetLayout(dev, &li, NULL, &x->dsl)) return -1;
   VkPipelineLayoutCreateInfo pl = {.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO, .setLayoutCount = 1, .pSetLayouts = &x->dsl};
   if (vkCreatePipelineLayout(dev, &pl, NULL, &x->pl)) return -1;
   VkDescriptorPoolSize ps[2] = {{VK_DESCRIPTOR_TYPE_ACCELERATION_STRUCTURE_KHR, 1}, {VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1}};
   VkDescriptorPoolCreateInfo pi = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO, .maxSets = 1, .poolSizeCount = 2, .pPoolSizes = ps}; VkDescriptorPool pool;
   if (vkCreateDescriptorPool(dev, &pi, NULL, &pool)) return -1;
   VkDescriptorSetAllocateInfo ai = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO, .descriptorPool = pool, .descriptorSetCount = 1, .pSetLayouts = &x->dsl};
   if (vkAllocateDescriptorSets(dev, &ai, &x->set)) return -1;
   VkWriteDescriptorSetAccelerationStructureKHR wa = {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET_ACCELERATION_STRUCTURE_KHR, .accelerationStructureCount = 1, .pAccelerationStructures = &x->tlas};
   VkDescriptorBufferInfo bi = {x->out.b, 0, VK_WHOLE_SIZE};
   VkWriteDescriptorSet w[2] = {{.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .pNext = &wa, .dstSet = x->set, .dstBinding = 0, .descriptorCount = 1, .descriptorType = VK_DESCRIPTOR_TYPE_ACCELERATION_STRUCTURE_KHR},
                                {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstSet = x->set, .dstBinding = 1, .descriptorCount = 1, .descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, .pBufferInfo = &bi}};
   vkUpdateDescriptorSets(dev, 2, w, 0, NULL); return 0;
}

static void check_rays(const struct rt_ctx *x, const char *what)
{
   const float *r = x->out.map; int bad = 0; char det[256] = "";
   for (int i = 0; i < 4; i++) {
      int hit = r[i * 4] > 0.5f;
      int ok = hit == expect_hit[i] && (!hit || (fabsf(r[i * 4 + 1] - expect_t) < 1e-3f && r[i * 4 + 2] == 0.0f));
      if (!ok) bad++;
      size_t l = strlen(det); snprintf(det + l, sizeof det - l, " [%d: hit=%g t=%g prim=%g]", i, r[i * 4], r[i * 4 + 1], r[i * 4 + 2]);
   }
   if (bad) result(0, "%s: %d of 4 rays wrong:%s", what, bad, det); else result(1, "%s: 3 hits at t=2 prim 0, 1 miss", what);
}

static const char *rt_exts_q[] = {"VK_KHR_acceleration_structure", "VK_KHR_deferred_host_operations", "VK_KHR_ray_query"};
static const char *rt_exts_p[] = {"VK_KHR_acceleration_structure", "VK_KHR_deferred_host_operations", "VK_KHR_ray_tracing_pipeline"};

static void test_rq(void)
{
   cur_test = "ray_query";
   VkPhysicalDeviceRayQueryFeaturesKHR rq = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_RAY_QUERY_FEATURES_KHR};
   VkPhysicalDeviceAccelerationStructureFeaturesKHR as = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ACCELERATION_STRUCTURE_FEATURES_KHR, .pNext = &rq};
   VkPhysicalDeviceFeatures2 f2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, .pNext = &as};
   for (unsigned i = 0; i < 3; i++) if (!has_ext(rt_exts_q[i])) { char m[96]; snprintf(m, sizeof m, "%s not exposed", rt_exts_q[i]); skip(m); return; }
   ((PFN_vkGetPhysicalDeviceFeatures2)gipa(inst, "vkGetPhysicalDeviceFeatures2"))(pd, &f2);
   printf("  accelerationStructure=%u rayQuery=%u\n", as.accelerationStructure, rq.rayQuery);
   if (!as.accelerationStructure || !rq.rayQuery) { skip("feature bits off"); return; }
   VkPhysicalDeviceVulkan12Features v12 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES, .bufferDeviceAddress = VK_TRUE};
   VkPhysicalDeviceRayQueryFeaturesKHR erq = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_RAY_QUERY_FEATURES_KHR, .pNext = &v12, .rayQuery = VK_TRUE};
   VkPhysicalDeviceAccelerationStructureFeaturesKHR eas = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ACCELERATION_STRUCTURE_FEATURES_KHR, .pNext = &erq, .accelerationStructure = VK_TRUE};
   VkPhysicalDeviceFeatures2 e2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, .pNext = &eas};
   if (make_device(rt_exts_q, 3, &e2)) return;
   VkPhysicalDeviceAccelerationStructurePropertiesKHR ap = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ACCELERATION_STRUCTURE_PROPERTIES_KHR};
   VkPhysicalDeviceProperties2 p2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2, .pNext = &ap};
   ((PFN_vkGetPhysicalDeviceProperties2)gipa(inst, "vkGetPhysicalDeviceProperties2"))(pd, &p2);
   struct rt_ctx x = {0}; if (build_as(&x, &ap)) { result(0, "acceleration structure build"); return; }
   if (make_rt_set(&x, VK_SHADER_STAGE_COMPUTE_BIT)) { result(0, "descriptor setup"); return; }
   DP(vkCreateComputePipelines); DP(vkCmdBindPipeline); DP(vkCmdBindDescriptorSets); DP(vkCmdDispatch);
   VkShaderModule sm = mkshader("rq"); if (!sm) { result(0, "shader load"); return; }
   VkComputePipelineCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO, .stage = {.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, .stage = VK_SHADER_STAGE_COMPUTE_BIT, .module = sm, .pName = "main"}, .layout = x.pl};
   VkPipeline pipe; VK(vkCreateComputePipelines(dev, VK_NULL_HANDLE, 1, &ci, NULL, &pipe));
   struct cmd c; if (begin_cmd(&c)) { result(0, "cmd"); return; }
   vkCmdBindPipeline(c.cb, VK_PIPELINE_BIND_POINT_COMPUTE, pipe); vkCmdBindDescriptorSets(c.cb, VK_PIPELINE_BIND_POINT_COMPUTE, x.pl, 0, 1, &x.set, 0, NULL); vkCmdDispatch(c.cb, 1, 1, 1);
   VkResult r = submit_wait(&c); if (r) { result(0, "submit/wait = %d", r); return; }
   check_rays(&x, "compute ray query"); destroy_device();
}

static VkDeviceSize alignup(VkDeviceSize v, VkDeviceSize a) { return (v + a - 1) / a * a; }

static void test_rtp(void)
{
   cur_test = "ray_tracing_pipeline";
   VkPhysicalDeviceRayTracingPipelineFeaturesKHR rt = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_RAY_TRACING_PIPELINE_FEATURES_KHR};
   VkPhysicalDeviceAccelerationStructureFeaturesKHR as = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ACCELERATION_STRUCTURE_FEATURES_KHR, .pNext = &rt};
   VkPhysicalDeviceFeatures2 f2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, .pNext = &as};
   for (unsigned i = 0; i < 3; i++) if (!has_ext(rt_exts_p[i])) { char m[96]; snprintf(m, sizeof m, "%s not exposed", rt_exts_p[i]); skip(m); return; }
   ((PFN_vkGetPhysicalDeviceFeatures2)gipa(inst, "vkGetPhysicalDeviceFeatures2"))(pd, &f2);
   printf("  accelerationStructure=%u rayTracingPipeline=%u\n", as.accelerationStructure, rt.rayTracingPipeline);
   if (!as.accelerationStructure || !rt.rayTracingPipeline) { skip("feature bits off"); return; }
   VkPhysicalDeviceVulkan12Features v12 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES, .bufferDeviceAddress = VK_TRUE};
   VkPhysicalDeviceRayTracingPipelineFeaturesKHR ert = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_RAY_TRACING_PIPELINE_FEATURES_KHR, .pNext = &v12, .rayTracingPipeline = VK_TRUE};
   VkPhysicalDeviceAccelerationStructureFeaturesKHR eas = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ACCELERATION_STRUCTURE_FEATURES_KHR, .pNext = &ert, .accelerationStructure = VK_TRUE};
   VkPhysicalDeviceFeatures2 e2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, .pNext = &eas};
   if (make_device(rt_exts_p, 3, &e2)) return;
   VkPhysicalDeviceRayTracingPipelinePropertiesKHR rp = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_RAY_TRACING_PIPELINE_PROPERTIES_KHR};
   VkPhysicalDeviceAccelerationStructurePropertiesKHR ap = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ACCELERATION_STRUCTURE_PROPERTIES_KHR, .pNext = &rp};
   VkPhysicalDeviceProperties2 p2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2, .pNext = &ap};
   ((PFN_vkGetPhysicalDeviceProperties2)gipa(inst, "vkGetPhysicalDeviceProperties2"))(pd, &p2);
   printf("  maxRayRecursionDepth=%u handleSize=%u handleAlign=%u baseAlign=%u\n", rp.maxRayRecursionDepth, rp.shaderGroupHandleSize, rp.shaderGroupHandleAlignment, rp.shaderGroupBaseAlignment);
   struct rt_ctx x = {0}; if (build_as(&x, &ap)) { result(0, "acceleration structure build"); return; }
   if (make_rt_set(&x, VK_SHADER_STAGE_RAYGEN_BIT_KHR)) { result(0, "descriptor setup"); return; }
   DP(vkCreateRayTracingPipelinesKHR); DP(vkGetRayTracingShaderGroupHandlesKHR); DP(vkCmdBindPipeline); DP(vkCmdBindDescriptorSets); DP(vkCmdTraceRaysKHR);
   VkShaderModule m[3] = {mkshader("rgen"), mkshader("rmiss"), mkshader("rchit")}; if (!m[0] || !m[1] || !m[2]) { result(0, "shader load"); return; }
   VkPipelineShaderStageCreateInfo st[3]; VkShaderStageFlagBits fl[3] = {VK_SHADER_STAGE_RAYGEN_BIT_KHR, VK_SHADER_STAGE_MISS_BIT_KHR, VK_SHADER_STAGE_CLOSEST_HIT_BIT_KHR};
   for (int i = 0; i < 3; i++) st[i] = (VkPipelineShaderStageCreateInfo){.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, .stage = fl[i], .module = m[i], .pName = "main"};
   VkRayTracingShaderGroupCreateInfoKHR gr[3] = {
      {.sType = VK_STRUCTURE_TYPE_RAY_TRACING_SHADER_GROUP_CREATE_INFO_KHR, .type = VK_RAY_TRACING_SHADER_GROUP_TYPE_GENERAL_KHR, .generalShader = 0, .closestHitShader = VK_SHADER_UNUSED_KHR, .anyHitShader = VK_SHADER_UNUSED_KHR, .intersectionShader = VK_SHADER_UNUSED_KHR},
      {.sType = VK_STRUCTURE_TYPE_RAY_TRACING_SHADER_GROUP_CREATE_INFO_KHR, .type = VK_RAY_TRACING_SHADER_GROUP_TYPE_GENERAL_KHR, .generalShader = 1, .closestHitShader = VK_SHADER_UNUSED_KHR, .anyHitShader = VK_SHADER_UNUSED_KHR, .intersectionShader = VK_SHADER_UNUSED_KHR},
      {.sType = VK_STRUCTURE_TYPE_RAY_TRACING_SHADER_GROUP_CREATE_INFO_KHR, .type = VK_RAY_TRACING_SHADER_GROUP_TYPE_TRIANGLES_HIT_GROUP_KHR, .generalShader = VK_SHADER_UNUSED_KHR, .closestHitShader = 2, .anyHitShader = VK_SHADER_UNUSED_KHR, .intersectionShader = VK_SHADER_UNUSED_KHR}};
   VkRayTracingPipelineCreateInfoKHR pi = {.sType = VK_STRUCTURE_TYPE_RAY_TRACING_PIPELINE_CREATE_INFO_KHR, .stageCount = 3, .pStages = st, .groupCount = 3, .pGroups = gr, .maxPipelineRayRecursionDepth = 1, .layout = x.pl};
   VkPipeline pipe; VK(vkCreateRayTracingPipelinesKHR(dev, VK_NULL_HANDLE, VK_NULL_HANDLE, 1, &pi, NULL, &pipe));
   uint32_t hs = rp.shaderGroupHandleSize; VkDeviceSize hstride = alignup(hs, rp.shaderGroupHandleAlignment), base = rp.shaderGroupBaseAlignment ? rp.shaderGroupBaseAlignment : 64;
   uint8_t *handles = malloc(3 * hs); VK(vkGetRayTracingShaderGroupHandlesKHR(dev, pipe, 0, 3, 3 * hs, handles));
   struct buf sbt; VkDeviceSize region = alignup(hstride, base);
   if (mkbuf(&sbt, region * 3 + base, VK_BUFFER_USAGE_SHADER_BINDING_TABLE_BIT_KHR)) { result(0, "sbt alloc"); return; }
   VkDeviceAddress sb = alignup(sbt.addr, base); VkDeviceSize off = sb - sbt.addr;
   for (int i = 0; i < 3; i++) memcpy((uint8_t *)sbt.map + off + i * region, handles + i * hs, hs);
   VkStridedDeviceAddressRegionKHR rg = {sb, hstride, hstride}, ms = {sb + region, hstride, hstride}, ht = {sb + 2 * region, hstride, hstride}, cl = {0, 0, 0};
   struct cmd c; if (begin_cmd(&c)) { result(0, "cmd"); return; }
   vkCmdBindPipeline(c.cb, VK_PIPELINE_BIND_POINT_RAY_TRACING_KHR, pipe); vkCmdBindDescriptorSets(c.cb, VK_PIPELINE_BIND_POINT_RAY_TRACING_KHR, x.pl, 0, 1, &x.set, 0, NULL);
   vkCmdTraceRaysKHR(c.cb, &rg, &ms, &ht, &cl, 4, 1, 1);
   VkResult r = submit_wait(&c); if (r) { result(0, "submit/wait = %d", r); return; }
   check_rays(&x, "vkCmdTraceRaysKHR"); destroy_device();
}

// ---------------------------------------------------------------- cooperative matrix
static void test_cmat(void)
{
   cur_test = "cooperative_matrix";
   const char *exts[] = {"VK_KHR_cooperative_matrix"};
   if (!has_ext(exts[0])) { skip("VK_KHR_cooperative_matrix not exposed"); return; }
   VkPhysicalDeviceCooperativeMatrixFeaturesKHR cf = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_COOPERATIVE_MATRIX_FEATURES_KHR};
   VkPhysicalDeviceFeatures2 f2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, .pNext = &cf};
   ((PFN_vkGetPhysicalDeviceFeatures2)gipa(inst, "vkGetPhysicalDeviceFeatures2"))(pd, &f2);
   PFN_vkGetPhysicalDeviceCooperativeMatrixPropertiesKHR gp = (PFN_vkGetPhysicalDeviceCooperativeMatrixPropertiesKHR)gipa(inst, "vkGetPhysicalDeviceCooperativeMatrixPropertiesKHR");
   uint32_t n = 0; gp(pd, &n, NULL); VkCooperativeMatrixPropertiesKHR *pp = calloc(n, sizeof *pp); for (uint32_t i = 0; i < n; i++) pp[i].sType = VK_STRUCTURE_TYPE_COOPERATIVE_MATRIX_PROPERTIES_KHR;
   gp(pd, &n, pp); int pick = -1;
   for (uint32_t i = 0; i < n; i++) {
      printf("  shape %u: M%u N%u K%u A=%d B=%d C=%d R=%d scope=%d sat=%u\n", i, pp[i].MSize, pp[i].NSize, pp[i].KSize, pp[i].AType, pp[i].BType, pp[i].CType, pp[i].ResultType, pp[i].scope, pp[i].saturatingAccumulation);
      if (pick < 0 && pp[i].AType == VK_COMPONENT_TYPE_FLOAT16_KHR && pp[i].BType == VK_COMPONENT_TYPE_FLOAT16_KHR && pp[i].CType == VK_COMPONENT_TYPE_FLOAT32_KHR &&
          pp[i].ResultType == VK_COMPONENT_TYPE_FLOAT32_KHR && pp[i].scope == VK_SCOPE_SUBGROUP_KHR && pp[i].MSize == pp[i].KSize && pp[i].KSize == pp[i].NSize) pick = i;
   }
   if (!cf.cooperativeMatrix) { skip("cooperativeMatrix feature off"); return; }
   if (pick < 0) { skip("no square f16*f16->f32 subgroup shape"); return; }
   VkPhysicalDeviceVulkan12Features v12 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES, .shaderFloat16 = VK_TRUE, .storageBuffer8BitAccess = VK_FALSE, .vulkanMemoryModel = VK_TRUE};
   VkPhysicalDeviceVulkan11Features v11 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_1_FEATURES, .pNext = &v12, .storageBuffer16BitAccess = VK_TRUE};
   VkPhysicalDeviceCooperativeMatrixFeaturesKHR ec = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_COOPERATIVE_MATRIX_FEATURES_KHR, .pNext = &v11, .cooperativeMatrix = VK_TRUE};
   VkPhysicalDeviceFeatures2 e2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, .pNext = &ec};
   if (make_device(exts, 1, &e2)) return;
   VkPhysicalDeviceVulkan11Properties p11 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_1_PROPERTIES};
   VkPhysicalDeviceProperties2 p2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2, .pNext = &p11};
   ((PFN_vkGetPhysicalDeviceProperties2)gipa(inst, "vkGetPhysicalDeviceProperties2"))(pd, &p2);
   uint32_t M = pp[pick].MSize, N = pp[pick].NSize, K = pp[pick].KSize;
   struct buf a, b, c2; if (mkbuf(&a, M * K * 2, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT) || mkbuf(&b, K * N * 2, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT) || mkbuf(&c2, M * N * 4, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT)) { result(0, "buffers"); return; }
   _Float16 *ah = a.map, *bh = b.map;
   for (uint32_t i = 0; i < M; i++) for (uint32_t k = 0; k < K; k++) ah[i * K + k] = (i == k) ? 1 : 0;      // identity
   for (uint32_t k = 0; k < K; k++) for (uint32_t j = 0; j < N; j++) bh[k * N + j] = (_Float16)(k * 3 + j + 1); // small integers, exact in f16
   DP(vkCreateDescriptorSetLayout); DP(vkCreatePipelineLayout); DP(vkCreateDescriptorPool); DP(vkAllocateDescriptorSets); DP(vkUpdateDescriptorSets);
   DP(vkCreateComputePipelines); DP(vkCmdBindPipeline); DP(vkCmdBindDescriptorSets); DP(vkCmdDispatch);
   VkDescriptorSetLayoutBinding lb[3]; for (int i = 0; i < 3; i++) lb[i] = (VkDescriptorSetLayoutBinding){i, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, VK_SHADER_STAGE_COMPUTE_BIT};
   VkDescriptorSetLayoutCreateInfo li = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO, .bindingCount = 3, .pBindings = lb}; VkDescriptorSetLayout dsl; VK(vkCreateDescriptorSetLayout(dev, &li, NULL, &dsl));
   VkPipelineLayoutCreateInfo pli = {.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO, .setLayoutCount = 1, .pSetLayouts = &dsl}; VkPipelineLayout pl; VK(vkCreatePipelineLayout(dev, &pli, NULL, &pl));
   VkDescriptorPoolSize ps = {VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 3}; VkDescriptorPoolCreateInfo dpi = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO, .maxSets = 1, .poolSizeCount = 1, .pPoolSizes = &ps}; VkDescriptorPool pool; VK(vkCreateDescriptorPool(dev, &dpi, NULL, &pool));
   VkDescriptorSetAllocateInfo dai = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO, .descriptorPool = pool, .descriptorSetCount = 1, .pSetLayouts = &dsl}; VkDescriptorSet set; VK(vkAllocateDescriptorSets(dev, &dai, &set));
   VkDescriptorBufferInfo bi[3] = {{a.b, 0, VK_WHOLE_SIZE}, {b.b, 0, VK_WHOLE_SIZE}, {c2.b, 0, VK_WHOLE_SIZE}}; VkWriteDescriptorSet w[3];
   for (int i = 0; i < 3; i++) w[i] = (VkWriteDescriptorSet){.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstSet = set, .dstBinding = i, .descriptorCount = 1, .descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, .pBufferInfo = &bi[i]};
   vkUpdateDescriptorSets(dev, 3, w, 0, NULL);
   VkShaderModule sm = mkshader("cmat"); if (!sm) { result(0, "shader load (cmat.spv missing: glslang too old for GL_KHR_cooperative_matrix?)"); return; }
   uint32_t sv[4] = {M, N, K, p11.subgroupSize}; VkSpecializationMapEntry me[4]; for (int i = 0; i < 4; i++) me[i] = (VkSpecializationMapEntry){i, i * 4, 4};
   VkSpecializationInfo si = {4, me, sizeof sv, sv};
   VkComputePipelineCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO, .stage = {.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, .stage = VK_SHADER_STAGE_COMPUTE_BIT, .module = sm, .pName = "main", .pSpecializationInfo = &si}, .layout = pl};
   VkPipeline pipe; VK(vkCreateComputePipelines(dev, VK_NULL_HANDLE, 1, &ci, NULL, &pipe));
   struct cmd c; if (begin_cmd(&c)) { result(0, "cmd"); return; }
   vkCmdBindPipeline(c.cb, VK_PIPELINE_BIND_POINT_COMPUTE, pipe); vkCmdBindDescriptorSets(c.cb, VK_PIPELINE_BIND_POINT_COMPUTE, pl, 0, 1, &set, 0, NULL); vkCmdDispatch(c.cb, 1, 1, 1);
   VkResult r = submit_wait(&c); if (r) { result(0, "submit/wait = %d", r); return; }
   const float *cc = c2.map; int bad = 0; for (uint32_t i = 0; i < M; i++) for (uint32_t j = 0; j < N; j++) if (cc[i * N + j] != (float)(i * 3 + j + 1)) bad++;
   if (bad) result(0, "%ux%ux%u f16->f32: %d of %u elements wrong (c[0]=%g c[1]=%g)", M, N, K, bad, M * N, cc[0], cc[1]); else result(1, "%ux%ux%u f16*f16->f32 identity multiply exact", M, N, K);
   destroy_device();
}

int main(int argc, char **argv)
{
   const char *which = "all";
   for (int i = 1; i < argc; i++) {
      if (!strcmp(argv[i], "-d") && i + 1 < argc) want_dev = argv[++i];
      else if (!strcmp(argv[i], "-s") && i + 1 < argc) shader_dir = argv[++i];
      else which = argv[i];
   }
   if (init_instance()) return 1;
   int all = !strcmp(which, "all");
   if (all || !strcmp(which, "meshonly")) test_mesh(0);
   if (all || !strcmp(which, "mesh")) test_mesh(1);
   if (all || !strcmp(which, "rq")) test_rq();
   if (all || !strcmp(which, "rtp")) test_rtp();
   if (all || !strcmp(which, "cmat")) test_cmat();
   printf("%d failure(s)\n", nfail);
   return nfail;
}
