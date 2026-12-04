#version 460
#extension GL_EXT_mesh_shader : require
layout(local_size_x = 1) in;
struct Payload { vec4 color; };
taskPayloadSharedEXT Payload pl;
void main() {
    pl.color = vec4(0.25, 0.5, 0.75, 1.0);
    EmitMeshTasksEXT(1, 1, 1);
}
