#version 460
#extension GL_EXT_ray_tracing : require
layout(set = 0, binding = 0) uniform accelerationStructureEXT tlas;
layout(set = 0, binding = 1) buffer Out { vec4 r[]; } outb;
layout(location = 0) rayPayloadEXT vec4 pay;
void main() {
    uint i = gl_LaunchIDEXT.x;
    vec2 xy[4] = vec2[4](vec2(0.0, -0.5), vec2(0.0, 0.5), vec2(0.9, 0.9), vec2(-0.5, -0.9));
    pay = vec4(0.0, -1.0, -1.0, 0.0);
    traceRayEXT(tlas, gl_RayFlagsOpaqueEXT, 0xFF, 0, 0, 0, vec3(xy[i], -2.0), 0.001, vec3(0, 0, 1), 100.0, 0);
    outb.r[i] = pay;
}
