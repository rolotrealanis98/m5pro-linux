// rqprobe2: headless ray-query candidate probes for the M5 hardware RT issues (vulkan-features-1 Results 3).
//   rqprobe2 [-s SHADERDIR] inst N [RAYS]     N non-opaque instances stacked along +z (alternating a 1-triangle and a
//                                            2-triangle BLAS); every candidate is enumerated, none confirmed. Checks
//                                            that each candidate's instance id/custom index/primitive matches its t.
//   rqprobe2 [-s SHADERDIR] aabb K [STRIDE]  one BLAS of K AABBs side by side (data stride 24 or 32), one ray per AABB.
//                                            Checks that ray k gets exactly one AABB candidate, primitive k.
// Prints PASS/FAIL lines and the first mismatches. Exit status: 0 pass, 1 fail, 2 setup error.
#include "common.inc"

#define MAXC 64
struct rec { uint32_t inst, custom, prim, tbits, kind, geom, pad0, pad1; };

struct as_obj { struct buf b; VkAccelerationStructureKHR as; VkDeviceAddress addr; };

static int build_one(struct as_obj *o, VkAccelerationStructureBuildGeometryInfoKHR *bi, uint32_t prims,
                     VkAccelerationStructureTypeKHR type, struct buf *scratch, VkDeviceSize al)
{
   DP(vkCreateAccelerationStructureKHR); DP(vkGetAccelerationStructureBuildSizesKHR); DP(vkCmdBuildAccelerationStructuresKHR);
   DP(vkGetAccelerationStructureDeviceAddressKHR);
   VkAccelerationStructureBuildSizesInfoKHR bs = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_BUILD_SIZES_INFO_KHR};
   vkGetAccelerationStructureBuildSizesKHR(dev, VK_ACCELERATION_STRUCTURE_BUILD_TYPE_DEVICE_KHR, bi, &prims, &bs);
   if (mkbuf(&o->b, bs.accelerationStructureSize, VK_BUFFER_USAGE_ACCELERATION_STRUCTURE_STORAGE_BIT_KHR)) return -1;
   VkAccelerationStructureCreateInfoKHR ci = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_CREATE_INFO_KHR, .buffer = o->b.b,
      .size = bs.accelerationStructureSize, .type = type};
   if (vkCreateAccelerationStructureKHR(dev, &ci, NULL, &o->as)) return -1;
   if (mkbuf(scratch, bs.buildScratchSize + al, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT)) return -1;
   bi->dstAccelerationStructure = o->as;
   bi->scratchData.deviceAddress = (scratch->addr + al - 1) / al * al;
   VkAccelerationStructureBuildRangeInfoKHR range = {.primitiveCount = prims};
   const VkAccelerationStructureBuildRangeInfoKHR *pr = &range;
   struct cmd c; if (begin_cmd(&c)) return -1;
   vkCmdBuildAccelerationStructuresKHR(c.cb, 1, bi, &pr);
   if (submit_wait(&c)) return -1;
   VkAccelerationStructureDeviceAddressInfoKHR da = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_DEVICE_ADDRESS_INFO_KHR, .accelerationStructure = o->as};
   o->addr = vkGetAccelerationStructureDeviceAddressKHR(dev, &da);
   return 0;
}

static int blas_opaque = 0;
static int blas_tris(struct as_obj *o, const float *v, uint32_t ntri, VkDeviceSize al)
{
   struct buf vb, scratch;
   if (mkbuf(&vb, ntri * 36, VK_BUFFER_USAGE_ACCELERATION_STRUCTURE_BUILD_INPUT_READ_ONLY_BIT_KHR)) return -1;
   memcpy(vb.map, v, ntri * 36);
   VkAccelerationStructureGeometryKHR g = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_GEOMETRY_KHR, .geometryType = VK_GEOMETRY_TYPE_TRIANGLES_KHR,
      .flags = blas_opaque ? VK_GEOMETRY_OPAQUE_BIT_KHR : 0, .geometry.triangles = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_GEOMETRY_TRIANGLES_DATA_KHR,
      .vertexFormat = VK_FORMAT_R32G32B32_SFLOAT, .vertexData.deviceAddress = vb.addr, .vertexStride = 12,
      .maxVertex = ntri * 3 - 1, .indexType = VK_INDEX_TYPE_NONE_KHR}};
   VkAccelerationStructureBuildGeometryInfoKHR bi = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_BUILD_GEOMETRY_INFO_KHR,
      .type = VK_ACCELERATION_STRUCTURE_TYPE_BOTTOM_LEVEL_KHR, .mode = VK_BUILD_ACCELERATION_STRUCTURE_MODE_BUILD_KHR, .geometryCount = 1, .pGeometries = &g};
   return build_one(o, &bi, ntri, VK_ACCELERATION_STRUCTURE_TYPE_BOTTOM_LEVEL_KHR, &scratch, al);
}

static int cts_layout = 0;   /* aabbcts: the four quadrant boxes of the CTS padded case */
static const float cts_boxes[4][6] = {{0, 0, -0.1f, 0.5f, 0.5f, 0.1f}, {0.5f, 0.5f, -0.1f, 1, 1, 0.1f},
                                      {0, 0.5f, -0.1f, 0.5f, 1, 0.1f}, {0.5f, 0, -0.1f, 1, 0.5f, 0.1f}};
static int blas_aabbs(struct as_obj *o, uint32_t k, uint32_t stride, VkDeviceSize al)
{
   struct buf ab, scratch;
   if (mkbuf(&ab, k * stride, VK_BUFFER_USAGE_ACCELERATION_STRUCTURE_BUILD_INPUT_READ_ONLY_BIT_KHR)) return -1;
   for (uint32_t i = 0; i < k; i++) {
      float *a = (float *)((uint8_t *)ab.map + i * stride);
      a[0] = (float)i; a[1] = 0.0f; a[2] = -0.1f; a[3] = (float)i + 0.8f; a[4] = 1.0f; a[5] = 0.1f;
      if (cts_layout) memcpy(a, cts_boxes[i], sizeof cts_boxes[i]);
      if (stride >= 32) { a[6] = NAN; a[7] = NAN; } // padding the build must skip
   }
   VkAccelerationStructureGeometryKHR g = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_GEOMETRY_KHR, .geometryType = VK_GEOMETRY_TYPE_AABBS_KHR,
      .flags = 0, .geometry.aabbs = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_GEOMETRY_AABBS_DATA_KHR, .data.deviceAddress = ab.addr, .stride = stride}};
   VkAccelerationStructureBuildGeometryInfoKHR bi = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_BUILD_GEOMETRY_INFO_KHR,
      .type = VK_ACCELERATION_STRUCTURE_TYPE_BOTTOM_LEVEL_KHR, .mode = VK_BUILD_ACCELERATION_STRUCTURE_MODE_BUILD_KHR, .geometryCount = 1, .pGeometries = &g};
   return build_one(o, &bi, k, VK_ACCELERATION_STRUCTURE_TYPE_BOTTOM_LEVEL_KHR, &scratch, al);
}

static int tlas(struct as_obj *o, const VkAccelerationStructureInstanceKHR *in, uint32_t n, VkDeviceSize al)
{
   struct buf ib, scratch;
   if (mkbuf(&ib, n * sizeof *in, VK_BUFFER_USAGE_ACCELERATION_STRUCTURE_BUILD_INPUT_READ_ONLY_BIT_KHR)) return -1;
   memcpy(ib.map, in, n * sizeof *in);
   VkAccelerationStructureGeometryKHR g = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_GEOMETRY_KHR, .geometryType = VK_GEOMETRY_TYPE_INSTANCES_KHR,
      .geometry.instances = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_GEOMETRY_INSTANCES_DATA_KHR, .data.deviceAddress = ib.addr}};
   VkAccelerationStructureBuildGeometryInfoKHR bi = {.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_BUILD_GEOMETRY_INFO_KHR,
      .type = VK_ACCELERATION_STRUCTURE_TYPE_TOP_LEVEL_KHR, .mode = VK_BUILD_ACCELERATION_STRUCTURE_MODE_BUILD_KHR, .geometryCount = 1, .pGeometries = &g};
   return build_one(o, &bi, n, VK_ACCELERATION_STRUCTURE_TYPE_TOP_LEVEL_KHR, &scratch, al);
}

static const char *exts[] = {"VK_KHR_acceleration_structure", "VK_KHR_deferred_host_operations", "VK_KHR_ray_query"};

static int setup(VkDeviceSize *al)
{
   VkPhysicalDeviceVulkan12Features v12 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES, .bufferDeviceAddress = VK_TRUE};
   VkPhysicalDeviceRayQueryFeaturesKHR erq = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_RAY_QUERY_FEATURES_KHR, .pNext = &v12, .rayQuery = VK_TRUE};
   VkPhysicalDeviceAccelerationStructureFeaturesKHR eas = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ACCELERATION_STRUCTURE_FEATURES_KHR, .pNext = &erq, .accelerationStructure = VK_TRUE};
   VkPhysicalDeviceFeatures2 e2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, .pNext = &eas};
   if (make_device(exts, 3, &e2)) return -1;
   VkPhysicalDeviceAccelerationStructurePropertiesKHR ap = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ACCELERATION_STRUCTURE_PROPERTIES_KHR};
   VkPhysicalDeviceProperties2 p2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2, .pNext = &ap};
   ((PFN_vkGetPhysicalDeviceProperties2)gipa(inst, "vkGetPhysicalDeviceProperties2"))(pd, &p2);
   *al = ap.minAccelerationStructureScratchOffsetAlignment ? ap.minAccelerationStructureScratchOffsetAlignment : 256;
   return 0;
}

// Dispatch `shader` over `rays` invocations with the TLAS at binding 0, `out` at 1 and the push constant word.
static int run(const char *shader, VkAccelerationStructureKHR t, struct buf *out, uint32_t rays, uint32_t push)
{
   DP(vkCreateDescriptorSetLayout); DP(vkCreatePipelineLayout); DP(vkCreateDescriptorPool); DP(vkAllocateDescriptorSets);
   DP(vkUpdateDescriptorSets); DP(vkCreateComputePipelines); DP(vkCmdBindPipeline); DP(vkCmdBindDescriptorSets);
   DP(vkCmdDispatch); DP(vkCmdPushConstants);
   VkDescriptorSetLayoutBinding b[2] = {{0, VK_DESCRIPTOR_TYPE_ACCELERATION_STRUCTURE_KHR, 1, VK_SHADER_STAGE_COMPUTE_BIT},
                                        {1, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, VK_SHADER_STAGE_COMPUTE_BIT}};
   VkDescriptorSetLayoutCreateInfo li = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO, .bindingCount = 2, .pBindings = b};
   VkDescriptorSetLayout dsl; if (vkCreateDescriptorSetLayout(dev, &li, NULL, &dsl)) return -1;
   VkPushConstantRange pr = {VK_SHADER_STAGE_COMPUTE_BIT, 0, 4};
   VkPipelineLayoutCreateInfo pl = {.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO, .setLayoutCount = 1, .pSetLayouts = &dsl,
      .pushConstantRangeCount = 1, .pPushConstantRanges = &pr};
   VkPipelineLayout lay; if (vkCreatePipelineLayout(dev, &pl, NULL, &lay)) return -1;
   VkDescriptorPoolSize ps[2] = {{VK_DESCRIPTOR_TYPE_ACCELERATION_STRUCTURE_KHR, 1}, {VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1}};
   VkDescriptorPoolCreateInfo pi = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO, .maxSets = 1, .poolSizeCount = 2, .pPoolSizes = ps};
   VkDescriptorPool pool; if (vkCreateDescriptorPool(dev, &pi, NULL, &pool)) return -1;
   VkDescriptorSetAllocateInfo ai = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO, .descriptorPool = pool, .descriptorSetCount = 1, .pSetLayouts = &dsl};
   VkDescriptorSet set; if (vkAllocateDescriptorSets(dev, &ai, &set)) return -1;
   VkWriteDescriptorSetAccelerationStructureKHR wa = {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET_ACCELERATION_STRUCTURE_KHR, .accelerationStructureCount = 1, .pAccelerationStructures = &t};
   VkDescriptorBufferInfo dbi = {out->b, 0, VK_WHOLE_SIZE};
   VkWriteDescriptorSet w[2] = {{.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .pNext = &wa, .dstSet = set, .dstBinding = 0, .descriptorCount = 1, .descriptorType = VK_DESCRIPTOR_TYPE_ACCELERATION_STRUCTURE_KHR},
                                {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstSet = set, .dstBinding = 1, .descriptorCount = 1, .descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, .pBufferInfo = &dbi}};
   vkUpdateDescriptorSets(dev, 2, w, 0, NULL);
   VkShaderModule sm = mkshader(shader); if (!sm) return -1;
   VkComputePipelineCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO, .stage = {.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,
      .stage = VK_SHADER_STAGE_COMPUTE_BIT, .module = sm, .pName = "main"}, .layout = lay};
   VkPipeline pipe; if (vkCreateComputePipelines(dev, VK_NULL_HANDLE, 1, &ci, NULL, &pipe)) { puts("  pipeline creation failed"); return -1; }
   struct cmd c; if (begin_cmd(&c)) return -1;
   vkCmdBindPipeline(c.cb, VK_PIPELINE_BIND_POINT_COMPUTE, pipe);
   vkCmdBindDescriptorSets(c.cb, VK_PIPELINE_BIND_POINT_COMPUTE, lay, 0, 1, &set, 0, NULL);
   vkCmdPushConstants(c.cb, lay, VK_SHADER_STAGE_COMPUTE_BIT, 0, 4, &push);
   vkCmdDispatch(c.cb, (rays + 31) / 32, 1, 1);
   VkResult r = submit_wait(&c); if (r) { printf("  submit/wait = %d\n", r); return -1; }
   return 0;
}

static float tf(uint32_t b) { float f; memcpy(&f, &b, 4); return f; }

static int test_inst(uint32_t n, uint32_t rays, int confirm)
{
   const int mixed = confirm == 2;   /* instm: every third instance an opaque right-half triangle */
   cur_test = mixed ? "instm" : confirm ? "instc" : "inst";
   VkDeviceSize al; if (setup(&al)) return 2;
   // X: one big triangle; Y: a quad split along x = -y (rays keep away from it).
   const float x[9] = {-4, -4, 0, 4, -4, 0, 0, 4, 0};
   const float y[18] = {-2, -2, 0, 2, -2, 0, -2, 2, 0, 2, -2, 0, 2, 2, 0, -2, 2, 0};
   const float o[9] = {0, -10, 0, 10, 0, 0, 0, 10, 0};
   struct as_obj bx, by, bo, tl;
   if (blas_tris(&bx, x, 1, al) || blas_tris(&by, y, 2, al)) { result(0, "BLAS build"); return 2; }
   blas_opaque = 1;
   if (mixed && blas_tris(&bo, o, 1, al)) { result(0, "BLAS build"); return 2; }
   blas_opaque = 0;
   VkAccelerationStructureInstanceKHR *in = calloc(n, sizeof *in);
   for (uint32_t i = 0; i < n; i++) {
      VkTransformMatrixKHR m = {{{1, 0, 0, 0}, {0, 1, 0, 0}, {0, 0, 1, 1.0f + (float)i}}};
      in[i].transform = m; in[i].instanceCustomIndex = 1000 + i; in[i].mask = 0xff;
      in[i].flags = VK_GEOMETRY_INSTANCE_TRIANGLE_FACING_CULL_DISABLE_BIT_KHR;
      in[i].accelerationStructureReference = (mixed && i % 3 == 2) ? bo.addr : (i & 1) ? by.addr : bx.addr;
   }
   if (tlas(&tl, in, n, al)) { result(0, "TLAS build"); return 2; }
   struct buf out; if (mkbuf(&out, (size_t)rays * (MAXC + 1) * sizeof(struct rec), VK_BUFFER_USAGE_STORAGE_BUFFER_BIT)) return 2;
   if (run(confirm ? "instc" : "inst", tl.as, &out, rays, n)) { result(0, "dispatch"); return 2; }
   const struct rec *r = out.map;
   unsigned bad_inst = 0, bad_custom = 0, bad_prim = 0, bad_count = 0, total = 0, shown = 0;
   for (uint32_t ray = 0; ray < rays; ray++) {
      const struct rec *h = &r[ray * (MAXC + 1)];
      uint32_t cnt = h->inst;
      // ray xy (same formula as the shader)
      float rx = -0.9f + 1.8f * (float)(ray % 16) / 15.0f + 0.013f, ry = -0.9f + 1.8f * (float)(ray / 16 % 16) / 15.0f + 0.007f;
      if (confirm) {
         /* Expected committed hit: the nearest instance whose (id, primitive) the shader confirms. */
         int want = -1; uint32_t wprim = 0;
         for (uint32_t i = 0; i < n && want < 0; i++) {
            if (mixed && i % 3 == 2) {
               if (rx > 0.0f) { want = (int)i; wprim = 0; }
               continue;
            }
            uint32_t p = (i & 1) ? (rx + ry > 0.0f ? 1u : 0u) : 0u;
            if ((i * 7 + p * 3) % 5 == 0) { want = (int)i; wprim = p; }
         }
         int got = h->custom == 0xffffffffu ? -1 : (int)h->custom;
         if (got != want || (want >= 0 && (h->prim != wprim || fabsf(tf(h->tbits) - (2.0f + want)) > 1e-3f))) {
            bad_inst++;
            if (shown < 24) { printf("  ray %u: committed inst %d prim %u t %.4f, want inst %d prim %u (%u candidates)\n", ray, got, h->prim, tf(h->tbits), want, wprim, cnt); shown++; }
         }
         continue;
      }
      if (cnt != n) { bad_count++; if (shown < 8) { printf("  ray %u (%.3f,%.3f): %u candidates, want %u\n", ray, rx, ry, cnt, n); shown++; } }
      for (uint32_t k = 0; k < cnt && k < MAXC; k++) {
         const struct rec *c = &h[1 + k]; total++;
         float t = tf(c->tbits);
         int want = (int)lroundf(t - 2.0f);   // origin z = -1, instance i at z = 1 + i
         uint32_t want_prim = (want & 1) ? (rx + ry > 0.0f ? 1u : 0u) : 0u;
         int bi = (int)c->inst != want, bc = c->custom != 1000u + (uint32_t)want, bp = c->prim != want_prim;
         bad_inst += bi; bad_custom += bc; bad_prim += bp;
         if ((bi || bc || bp) && shown < 24) {
            printf("  ray %u cand %u: t=%.4f -> instance %d; got inst=%u custom=%u prim=%u (want prim %u) kind=%u\n",
                   ray, k, t, want, c->inst, c->custom, c->prim, want_prim, c->kind);
            shown++;
         }
      }
   }
   int ok = !bad_inst && !bad_custom && !bad_prim && !bad_count;
   result(ok, "%u instances, %u rays, %u candidates: wrong instance %u, wrong custom index %u, wrong primitive %u, rays with wrong count %u",
          n, rays, total, bad_inst, bad_custom, bad_prim, bad_count);
   destroy_device();
   return ok ? 0 : 1;
}

static int test_aabb(uint32_t k, uint32_t stride)
{
   cur_test = "aabb";
   VkDeviceSize al; if (setup(&al)) return 2;
   struct as_obj ba, tl;
   if (blas_aabbs(&ba, k, stride, al)) { result(0, "BLAS build"); return 2; }
   VkAccelerationStructureInstanceKHR in = {.transform = {{{1, 0, 0, 0}, {0, 1, 0, 0}, {0, 0, 1, 0}}}, .instanceCustomIndex = 7, .mask = 0xff,
      .accelerationStructureReference = ba.addr};
   if (tlas(&tl, &in, 1, al)) { result(0, "TLAS build"); return 2; }
   uint32_t rays = k * 4;   // four rays per box
   struct buf out; if (mkbuf(&out, (size_t)rays * (MAXC + 1) * sizeof(struct rec), VK_BUFFER_USAGE_STORAGE_BUFFER_BIT)) return 2;
   if (run("aabb", tl.as, &out, rays, k)) { result(0, "dispatch"); return 2; }
   const struct rec *r = out.map; unsigned bad = 0, shown = 0;
   for (uint32_t ray = 0; ray < rays; ray++) {
      const struct rec *h = &r[ray * (MAXC + 1)];
      uint32_t want = ray / 4, cnt = h->inst;
      int ok = cnt == 1 && h[1].kind == 1 && h[1].prim == want && h[1].geom == 0 && h[1].inst == 0;
      if (!ok) {
         bad++;
         if (shown++ < 16) {
            printf("  ray %u (box %u): %u candidates", ray, want, cnt);
            for (uint32_t c = 0; c < cnt && c < 4; c++) printf(" [kind=%u prim=%u geom=%u inst=%u custom=%u]", h[1 + c].kind, h[1 + c].prim, h[1 + c].geom, h[1 + c].inst, h[1 + c].custom);
            printf("\n");
         }
      }
   }
   result(!bad, "%u AABBs, data stride %u: %u of %u rays wrong", k, stride, bad, rays);
   destroy_device();
   return bad ? 1 : 0;
}

static int test_aabbcts(uint32_t n, uint32_t stride)
{
   cur_test = "aabbcts";
   cts_layout = 1;
   VkDeviceSize al; if (setup(&al)) return 2;
   struct as_obj ba, tl;
   if (blas_aabbs(&ba, 4, stride, al)) { result(0, "BLAS build"); return 2; }
   VkAccelerationStructureInstanceKHR *in = calloc(n, sizeof *in);
   for (uint32_t i = 0; i < n; i++) {
      VkTransformMatrixKHR m = {{{1, 0, 0, 2.0f * (float)i}, {0, 1, 0, 0}, {0, 0, 1, 0}}};
      in[i].transform = m; in[i].instanceCustomIndex = 1000 + i; in[i].mask = 0xff;
      in[i].accelerationStructureReference = ba.addr;
   }
   if (tlas(&tl, in, n, al)) { result(0, "TLAS build"); return 2; }
   uint32_t rays = n * 4;
   struct buf out; if (mkbuf(&out, (size_t)rays * (MAXC + 1) * sizeof(struct rec), VK_BUFFER_USAGE_STORAGE_BUFFER_BIT)) return 2;
   if (run("aabbcts", tl.as, &out, rays, n)) { result(0, "dispatch"); return 2; }
   const struct rec *r = out.map; unsigned bad = 0, shown = 0;
   for (uint32_t ray = 0; ray < rays; ray++) {
      const struct rec *h = &r[ray * (MAXC + 1)];
      uint32_t want_inst = ray / 4, want_prim = ray % 4, cnt = h->inst;
      int ok = cnt == 1 && h[1].kind == 1 && h[1].prim == want_prim && h[1].inst == want_inst && h[1].custom == 1000 + want_inst;
      if (!ok) {
         bad++;
         if (shown++ < 16) {
            printf("  ray %u (inst %u quadrant %u): %u candidates", ray, want_inst, want_prim, cnt);
            for (uint32_t c = 0; c < cnt && c < 4; c++) printf(" [kind=%u prim=%u geom=%u inst=%u custom=%u]", h[1 + c].kind, h[1 + c].prim, h[1 + c].geom, h[1 + c].inst, h[1 + c].custom);
            printf("\n");
         }
      }
   }
   result(!bad, "%u instances of 4 quadrant AABBs, data stride %u: %u of %u rays wrong", n, stride, bad, rays);
   destroy_device();
   return bad ? 1 : 0;
}

/* Rays down the shared corner and edges of the CTS quadrant boxes: each must see at least one AABB candidate of
 * its own instance (any of the boxes touching the point). */
static int test_aabbcorner(uint32_t n, uint32_t stride)
{
   cur_test = "aabbcorner";
   cts_layout = 1;
   VkDeviceSize al; if (setup(&al)) return 2;
   struct as_obj ba, tl;
   if (blas_aabbs(&ba, 4, stride, al)) { result(0, "BLAS build"); return 2; }
   VkAccelerationStructureInstanceKHR *in = calloc(n, sizeof *in);
   for (uint32_t i = 0; i < n; i++) {
      VkTransformMatrixKHR m = {{{1, 0, 0, 2.0f * (float)i}, {0, 1, 0, 0}, {0, 0, 1, 0}}};
      in[i].transform = m; in[i].instanceCustomIndex = 1000 + i; in[i].mask = 0xff;
      in[i].accelerationStructureReference = ba.addr;
   }
   if (tlas(&tl, in, n, al)) { result(0, "TLAS build"); return 2; }
   uint32_t rays = n * 5;
   struct buf out; if (mkbuf(&out, (size_t)rays * (MAXC + 1) * sizeof(struct rec), VK_BUFFER_USAGE_STORAGE_BUFFER_BIT)) return 2;
   if (run("aabbcorner", tl.as, &out, rays, n)) { result(0, "dispatch"); return 2; }
   const struct rec *r = out.map; unsigned bad = 0, shown = 0;
   static const char *what[5] = {"corner", "edge x=.5 y=.25", "edge x=.25 y=.5", "edge x=.75 y=.5", "edge x=.5 y=.75"};
   for (uint32_t ray = 0; ray < rays; ray++) {
      const struct rec *h = &r[ray * (MAXC + 1)];
      uint32_t cnt = h->inst; int ok = cnt >= 1;
      for (uint32_t c = 0; c < cnt && c < MAXC; c++) ok &= h[1 + c].kind == 1 && h[1 + c].inst == ray / 5 && h[1 + c].prim < 4;
      if (!ok) { bad++; if (shown++ < 12) printf("  ray %u (instance %u, %s): %u candidates\n", ray, ray / 5, what[ray % 5], cnt); }
   }
   result(!bad, "%u instances, rays on shared box faces, data stride %u: %u of %u rays wrong", n, stride, bad, rays);
   destroy_device();
   return bad ? 1 : 0;
}

/* grid G N: a BLAS of GxG non-opaque quads (2G^2 triangles, paired in the leaves) over [-1,1]^2, N instances at
 * z = 1+i shifted by 0.37 cell * i in x. Every candidate's instance, primitive and barycentrics are checked against
 * the geometry the ray crosses (rays within 1e-3 of an edge are skipped). */
static int test_grid(uint32_t g, uint32_t n, int zscale, int order)
{
   cur_test = "grid";
   VkDeviceSize al; if (setup(&al)) return 2;
   const float s = 2.0f / (float)g;
   float *v = malloc((size_t)g * g * 2 * 9 * sizeof(float));
   for (uint32_t cy = 0; cy < g; cy++) for (uint32_t cx = 0; cx < g; cx++) {
      float x0 = -1 + cx * s, y0 = -1 + cy * s, x1 = x0 + s, y1 = y0 + s;
      float t2[18] = {x0, y0, 0, x1, y0, 0, x0, y1, 0, x1, y0, 0, x1, y1, 0, x0, y1, 0};
      /* order 1: gpubench rt.scene grid() order, (a, c, b) and (a, d, c), sharing the diagonal a-c */
      float t3[18] = {x0, y0, 0, x1, y1, 0, x1, y0, 0, x0, y0, 0, x0, y1, 0, x1, y1, 0};
      if (order) memcpy(t2, t3, sizeof t3);
      memcpy(&v[(size_t)(cy * g + cx) * 18], t2, sizeof t2);
   }
   struct as_obj bg, tl;
   if (blas_tris(&bg, v, g * g * 2, al)) { result(0, "BLAS build"); return 2; }
   VkAccelerationStructureInstanceKHR *in = calloc(n, sizeof *in);
   for (uint32_t i = 0; i < n; i++) {
      /* zscale: z scale 0.5 / 1 / 3 by instance (the grid lies at z 0, so world t is unchanged) */
      float kz = zscale ? (i % 3 == 0 ? 0.5f : i % 3 == 1 ? 1.0f : 3.0f) : 1.0f;
      VkTransformMatrixKHR m = {{{1, 0, 0, 0.37f * s * (float)i}, {0, 1, 0, 0}, {0, 0, kz, 1.0f + (float)i}}};
      in[i].transform = m; in[i].instanceCustomIndex = 1000 + i; in[i].mask = 0xff;
      in[i].flags = VK_GEOMETRY_INSTANCE_TRIANGLE_FACING_CULL_DISABLE_BIT_KHR;
      in[i].accelerationStructureReference = bg.addr;
   }
   if (tlas(&tl, in, n, al)) { result(0, "TLAS build"); return 2; }
   const uint32_t rays = 256;
   struct buf out; if (mkbuf(&out, (size_t)rays * (MAXC + 1) * sizeof(struct rec), VK_BUFFER_USAGE_STORAGE_BUFFER_BIT)) return 2;
   if (run("inst", tl.as, &out, rays, n)) { result(0, "dispatch"); return 2; }
   const struct rec *r = out.map; unsigned bad = 0, total = 0, skipped = 0, shown = 0, missing = 0;
   for (uint32_t ray = 0; ray < rays; ray++) {
      const struct rec *h = &r[ray * (MAXC + 1)];
      float rx = -0.9f + 1.8f * (float)(ray % 16) / 15.0f + 0.013f, ry = -0.9f + 1.8f * (float)(ray / 16 % 16) / 15.0f + 0.007f;
      unsigned seen = 0;
      for (uint32_t k = 0; k < h->inst && k < MAXC; k++) {
         const struct rec *c = &h[1 + k]; total++;
         int i = (int)lroundf(tf(c->tbits) - 2.0f);
         float px = rx - 0.37f * s * (float)i, py = ry;
         float fx = (px + 1) / s, fy = (py + 1) / s; int cx = (int)floorf(fx), cy = (int)floorf(fy);
         float u = fx - cx, w = fy - cy;
         if (cx < 0 || cx >= (int)g || fabsf(u) < 1e-3f || fabsf(w) < 1e-3f || fabsf(u - 1) < 1e-3f || fabsf(w - 1) < 1e-3f ||
             fabsf(order ? u - w : u + w - 1) < 1e-3f) { skipped++; seen++; continue; }
         uint32_t kq = (uint32_t)(cy * (int)g + cx), wp;
         float b1, b2;
         if (!order) { wp = u + w < 1 ? 2 * kq : 2 * kq + 1; b1 = u + w < 1 ? u : u + w - 1; b2 = u + w < 1 ? w : 1 - u; }
         else if (u > w) { wp = 2 * kq; b1 = w; b2 = u - w; }
         else { wp = 2 * kq + 1; b1 = w - u; b2 = u; }
         int okc = (int)c->inst == i && c->custom == 1000u + (uint32_t)i && c->prim == wp &&
                   fabsf(tf(c->pad0) - b1) < 2e-3f && fabsf(tf(c->pad1) - b2) < 2e-3f;
         seen++;
         if (!okc) { bad++; if (shown++ < 20) printf("  ray %u cand %u: t-> inst %d: got inst %u prim %u bary (%.4f %.4f), want prim %u bary (%.4f %.4f)\n", ray, k, i, c->inst, c->prim, tf(c->pad0), tf(c->pad1), wp, b1, b2); }
      }
      /* every instance whose shifted grid covers the ray point must be seen */
      unsigned want = 0;
      for (uint32_t i = 0; i < n; i++) { float px = rx - 0.37f * s * (float)i; if (px >= -1 && px <= 1) want++; }
      if (seen != want) { missing++; if (shown++ < 20) printf("  ray %u: %u candidates, want %u\n", ray, seen, want); }
   }
   result(!bad && !missing, "%ux%u grid (%u triangles), %u instances: %u candidates, %u wrong, %u rays with wrong count, %u near edges skipped",
          g, g, g * g * 2, n, total, bad, missing, skipped);
   destroy_device();
   return (bad || missing) ? 1 : 0;
}

int main(int argc, char **argv)
{
   int a = 1;
   while (a + 1 < argc && argv[a][0] == '-') {
      if (!strcmp(argv[a], "-s")) shader_dir = argv[a + 1];
      else if (!strcmp(argv[a], "-d")) want_dev = argv[a + 1];
      a += 2;
   }
   setvbuf(stdout, NULL, _IOLBF, 0);
   if (a >= argc) { fprintf(stderr, "usage: rqprobe2 [-s DIR] inst N [RAYS] | aabb K [STRIDE]\n"); return 2; }
   if (init_instance()) return 2;
   if (!strcmp(argv[a], "inst"))
      return test_inst(a + 1 < argc ? atoi(argv[a + 1]) : 8, a + 2 < argc ? atoi(argv[a + 2]) : 256, 0);
   if (!strcmp(argv[a], "grid"))
      return test_grid(a + 1 < argc ? atoi(argv[a + 1]) : 16, a + 2 < argc ? atoi(argv[a + 2]) : 4, a + 3 < argc ? atoi(argv[a + 3]) : 0, a + 4 < argc ? atoi(argv[a + 4]) : 0);
   if (!strcmp(argv[a], "instm"))
      return test_inst(a + 1 < argc ? atoi(argv[a + 1]) : 8, a + 2 < argc ? atoi(argv[a + 2]) : 256, 2);
   if (!strcmp(argv[a], "instc"))
      return test_inst(a + 1 < argc ? atoi(argv[a + 1]) : 8, a + 2 < argc ? atoi(argv[a + 2]) : 256, 1);
   if (!strcmp(argv[a], "aabbcorner"))
      return test_aabbcorner(a + 1 < argc ? atoi(argv[a + 1]) : 4, a + 2 < argc ? atoi(argv[a + 2]) : 32);
   if (!strcmp(argv[a], "aabbcts"))
      return test_aabbcts(a + 1 < argc ? atoi(argv[a + 1]) : 4, a + 2 < argc ? atoi(argv[a + 2]) : 32);
   if (!strcmp(argv[a], "aabb"))
      return test_aabb(a + 1 < argc ? atoi(argv[a + 1]) : 4, a + 2 < argc ? atoi(argv[a + 2]) : 24);
   fprintf(stderr, "unknown test %s\n", argv[a]);
   return 2;
}
