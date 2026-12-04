#version 460
#extension GL_EXT_ray_tracing : require
layout(location = 0) rayPayloadInEXT vec4 pay;
hitAttributeEXT vec2 attr;
void main() { pay = vec4(1.0, gl_HitTEXT, float(gl_PrimitiveID), attr.x); }
