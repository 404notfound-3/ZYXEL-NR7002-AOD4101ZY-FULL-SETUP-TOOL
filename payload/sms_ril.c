#include <unistd.h>
#include <string.h>
#include <sys/file.h>
#include <fcntl.h>
extern int ql_sms_init(int),ql_sms_send_msg(void*,void*);
extern const char *lua_tolstring(void*,int,unsigned long*);
extern void lua_pushnumber(void*,double);
/* One call per standalone Lua process. Lock is released by process exit. */
int sms_submit(void *L){
 size_t n,len;
 const char *num=lua_tolstring(L,1,&n),*body=lua_tolstring(L,2,&len);
 int r=-101;
 if(!num||!body||n<4||n>16||len==0||len>160||strspn(num+(*num=='+'),"0123456789")!=n-(*num=='+'))goto done;
 for(size_t i=0;i<len;i++)if(body[i]<32||body[i]>126)goto done;
 int fd=open("/tmp/odu-sms.lock",O_WRONLY|O_CREAT|O_NOFOLLOW,0600);
 r=-102;
 if(fd<0||flock(fd,LOCK_EX|LOCK_NB))goto done;
 alarm(25);
 unsigned int msg[426]={0},res[1024]={0};
 memcpy((char*)msg+4,num,n);msg[65]=len;memcpy(msg+66,body,len);
 r=ql_sms_init(1);
 if(!r)r=ql_sms_send_msg(msg,res);
 alarm(0);
done:
 lua_pushnumber(L,r);
 return 1;
}
