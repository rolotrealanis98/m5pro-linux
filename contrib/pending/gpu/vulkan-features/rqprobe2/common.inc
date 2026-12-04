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

