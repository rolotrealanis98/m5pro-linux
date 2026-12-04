#version 460
#extension GL_EXT_mesh_shader : require
layout(local_size_x = 1) in;
layout(triangles, max_vertices = 3, max_primitives = 1) out;
layout(location = 0) out vec4 vcol[];
#ifdef USE_TASK
struct Payload { vec4 color; };
taskPayloadSharedEXT Payload pl;
#endif
void main() {
#ifdef USE_TASK
    vec4 c = pl.color;
#else
    vec4 c = vec4(0.25, 0.5, 0.75, 1.0);
#endif
    SetMeshOutputsEXT(3, 1);
    gl_MeshVerticesEXT[0].gl_Position = vec4(-1.0, -1.0, 0.0, 1.0);
    gl_MeshVerticesEXT[1].gl_Position = vec4( 3.0, -1.0, 0.0, 1.0);
    gl_MeshVerticesEXT[2].gl_Position = vec4(-1.0,  3.0, 0.0, 1.0);
    vcol[0] = c; vcol[1] = c; vcol[2] = c;
    gl_PrimitiveTriangleIndicesEXT[0] = uvec3(0, 1, 2);
}
