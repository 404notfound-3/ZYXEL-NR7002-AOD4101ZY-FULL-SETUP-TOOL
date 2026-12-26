function action_dial_call()
 local http=require"luci.http"
 local dp=require"luci.dispatcher"
 if not dp.context.authtoken or not dp.test_post_security() then return end
 local op=http.formvalue("op")
 local number=http.formvalue("dialNumber") or ""
 http.prepare_content("application/json")
 http.write(require"luci.jsonc".stringify(require"luci.voice_control".call(op,number)))
end
