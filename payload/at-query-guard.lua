local n=require"nixio"
local fs=require"nixio.fs"
local allowed={["AT+CPIN?"]=true,["AT+ESIMMAP?"]=true,["AT+EGREG?"]=true,["AT+EGMR=0,7"]=true}
local function read(path)
 local f=io.open(path)
 if not f then return "" end
 local s=f:read("*a")
 f:close()
 return s or ""
end
local function inspect(pid)
 local p="/proc/"..pid
 if fs.readlink(p.."/exe")~="/usr/bin/mipc_wan_cli" then return end
 local cmd=read(p.."/cmdline"):match("^[^%z]+%z%-%-at_cmd%z([^%z]+)%z$")
 if not allowed[cmd] then return end
 local a={}
 for x in read(p.."/stat"):gmatch("%S+") do a[#a+1]=x end
 if a[22] and a[3]=="R" then return a[22],a[14]+a[15],cmd,a[4] end
end
local group="/sys/fs/cgroup/at-query-guard"
local prev={}
local function orphan(parent)
 if parent=="1" then return true end
 local p="/proc/"..parent
 return read(p.."/stat"):match("^%d+ %(sh%) %S 1 ") and
  read(p.."/cmdline"):match("^sh%z%-c%zmipc_wan_cli %-%-at_cmd AT%+EGMR=0,7 |")
end
local function scan()
 local nextset={}
 for pid in fs.dir("/proc") do
  if pid:match("^%d+$") and read("/proc/"..pid.."/comm")=="mipc_wan_cli\n" then
   local id,cpu,cmd,parent=inspect(pid)
   if id then
    local old=prev[pid]
    local age=0
    if old and old.id==id and old.cmd==cmd and cpu>old.cpu then
     age=old.age+1
     if age>=4 and orphan(parent) and inspect(pid)==id then
      n.kill(tonumber(pid),15)
     elseif age>=2 and read("/proc/"..pid.."/cgroup")=="0::/\n" then
      local h=io.open(group.."/cgroup.procs","w")
      if h then
       if inspect(pid)==id then h:write(pid.."\n") end
       h:close()
      end
     end
    end
    nextset[pid]={id=id,cpu=cpu,cmd=cmd,age=age}
   end
  end
 end
 prev=nextset
end
while true do scan(); n.nanosleep(5,0) end
