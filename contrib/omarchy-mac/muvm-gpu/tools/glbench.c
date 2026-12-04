// glbench: the d3d11bench pixel workload in GLES 3 on an EGL surfaceless context, offscreen FBO.
// usage: glbench [seconds=10] [width=1920] [height=1080] [iter=64]
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
static const char *vs = "#version 300 es\nout vec2 uv; void main(){ vec2 p=vec2((gl_VertexID<<1)&2, gl_VertexID&2); uv=p; gl_Position=vec4(p*2.0-1.0,0,1);}";
static const char *fs = "#version 300 es\nprecision highp float; in vec2 uv; out vec4 o; uniform float t; uniform float iter;\n"
 "void main(){ vec2 z=(uv-0.5)*3.0; vec3 c=vec3(0); for(int k=0;k<int(iter);k++){ z=vec2(z.x*z.x-z.y*z.y,2.0*z.x*z.y)+vec2(sin(t*0.3),cos(t*0.2))*0.7;"
 " c+=0.02*vec3(sin(z.x+t),cos(z.y),sin(z.x*z.y)); } o=vec4(clamp(c,0.0,1.0),1);}";
static double now(void){ struct timespec ts; clock_gettime(CLOCK_MONOTONIC,&ts); return ts.tv_sec+ts.tv_nsec*1e-9; }
static GLuint sh(GLenum t,const char*s){ GLuint h=glCreateShader(t); glShaderSource(h,1,&s,0); glCompileShader(h); GLint ok; glGetShaderiv(h,GL_COMPILE_STATUS,&ok);
 if(!ok){ char l[2048]; glGetShaderInfoLog(h,2048,0,l); fprintf(stderr,"%s\n",l); exit(1);} return h; }
int main(int argc,char**argv){
 double secs=argc>1?atof(argv[1]):10; int W=argc>2?atoi(argv[2]):1920, H=argc>3?atoi(argv[3]):1080; float iter=argc>4?atof(argv[4]):64;
 PFNEGLGETPLATFORMDISPLAYEXTPROC gpd=(void*)eglGetProcAddress("eglGetPlatformDisplayEXT");
 EGLDisplay d=gpd(EGL_PLATFORM_SURFACELESS_MESA,EGL_DEFAULT_DISPLAY,0); eglInitialize(d,0,0); eglBindAPI(EGL_OPENGL_ES_API);
 EGLint ca[]={EGL_CONTEXT_MAJOR_VERSION,3,EGL_NONE}; EGLContext c=eglCreateContext(d,EGL_NO_CONFIG_KHR,EGL_NO_CONTEXT,ca);
 if(!c||!eglMakeCurrent(d,EGL_NO_SURFACE,EGL_NO_SURFACE,c)){ fprintf(stderr,"no context\n"); return 1; }
 printf("renderer: %s\n",glGetString(GL_RENDERER));
 GLuint p=glCreateProgram(); glAttachShader(p,sh(GL_VERTEX_SHADER,vs)); glAttachShader(p,sh(GL_FRAGMENT_SHADER,fs)); glLinkProgram(p); glUseProgram(p);
 GLuint tex,fbo,vao; glGenTextures(1,&tex); glBindTexture(GL_TEXTURE_2D,tex); glTexStorage2D(GL_TEXTURE_2D,1,GL_RGBA8,W,H);
 glGenFramebuffers(1,&fbo); glBindFramebuffer(GL_FRAMEBUFFER,fbo); glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,tex,0);
 glGenVertexArrays(1,&vao); glBindVertexArray(vao); glViewport(0,0,W,H);
 GLint ut=glGetUniformLocation(p,"t"), ui=glGetUniformLocation(p,"iter"); glUniform1f(ui,iter);
 double t0=now(); long n=0;
 for(;;){ double el=now()-t0; if(el>=secs) break; glUniform1f(ut,(float)el); glDrawArrays(GL_TRIANGLES,0,3); n++; if((n&3)==0) glFinish(); else glFlush(); }
 glFinish(); double el=now()-t0;
 printf("RESULT frames=%ld seconds=%.2f fps=%.1f size=%dx%d iter=%.0f\n",n,el,n/el,W,H,iter); return 0; }
