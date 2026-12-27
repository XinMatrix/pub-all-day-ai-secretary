package top.xinmatrix.secretarylab;

import android.content.Context;
import android.widget.Toast;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.*;
import javax.net.ssl.SSLSocket;
import org.json.*;

/** Encrypted display cache. Speaker vectors never leave the paired computer. */
final class SpeakerBook {
    private static volatile JSONObject current;
    static boolean person(String id){return id.matches("person_[a-f0-9]{16}_[A-Z]{1,2}");}

    static void load(Context c){
        if(current!=null)return;
        try{
            JSONObject data=NoteStore.speakers(c).load().optJSONObject(0);
            current=data!=null?data:new JSONObject();
        }catch(Exception ignored){}
    }

    static String name(String id){
        if("self".equals(id))return "我";
        if(!person(id))return "";
        JSONObject book=current, names=book==null?null:book.optJSONObject("names");
        String value=names==null?"":names.optString(id);
        return value.isEmpty()?"发言者 "+id.substring(id.lastIndexOf('_')+1):value;
    }

    static boolean known(String id){
        JSONObject book=current, names=book==null?null:book.optJSONObject("names");
        return person(id) && names!=null && names.has(id);
    }

    static String learned(JSONObject row){
        JSONObject book=current, stars=book==null?null:book.optJSONObject("stars");
        return stars==null?"":stars.optString(row.optString("sourceUid"));
    }

    // Called on the same serial queue as SpeechLog. A delayed snapshot from
    // the listening socket cannot resurrect a sample just withdrawn in Settings.
    private static void accept(Context c,JSONObject book) throws Exception{
        load(c);
        String scope=book.getString("scope");
        if(!scope.matches("[a-f0-9]{24}") || book.getJSONObject("names").length()>52
                || book.getJSONObject("stars").length()>428)throw new IOException();
        if(current!=null && scope.equals(current.optString("scope"))
                && current.optLong("revision",-1)>=book.getLong("revision"))return;
        NoteStore.speakers(c).save(new JSONArray().put(book));
        current=book;
        SpeechLog.revision++;
    }

    static void receive(Context context,JSONObject book){
        if(book==null)return;
        Context c=context.getApplicationContext();
        NoteStore.IO.execute(()->{
            try{accept(c,book);}catch(Exception e){notice(c,"发言人标记同步失败，请重新连接");}
        });
    }

    static void clear(Context context){
        Context c=context.getApplicationContext();
        NoteStore.IO.execute(()->{
            try{NoteStore.speakers(c).save(new JSONArray());current=null;SpeechLog.revision++;}
            catch(Exception e){notice(c,"手机上的发言人标记未清除");}
        });
    }

    private static void notice(Context c,String text){
        Assistant.UI.post(()->{
            if(Assistant.visible && Assistant.unlocked(c))Toast.makeText(c,text,Toast.LENGTH_SHORT).show();
        });
    }

    static void edit(Context context,JSONObject row,String op,String value){
        Context c=context.getApplicationContext();
        JSONObject snapshot=current;
        String learned=learned(row);
        String id=learned.isEmpty()?row.optString("speaker"):learned;
        if("incorrect".equals(op) && learned.isEmpty() && !known(id)){
            SpeechLog.setSpeaker(c,row,value);
            return;
        }
        new Thread(()->{
            try(SSLSocket socket=Peer.connect(c,s->{})){
                socket.setSoTimeout(12000);
                BufferedReader input=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.UTF_8));
                OutputStream out=socket.getOutputStream();
                if(!"READY".equals(Peer.authenticate(input,out,"speaker-edit/1")))throw new IOException();
                JSONObject request=new JSONObject().put("op",op).put("scope",snapshot.getString("scope"))
                    .put("uid",row.optString("sourceUid")).put("id",id).put("name",value)
                    .put("date",new SimpleDateFormat("yyyy-MM-dd",Locale.US).format(new Date(row.optLong("at"))));
                out.write((request+"\n").getBytes(StandardCharsets.UTF_8));
                out.flush();
                String result=input.readLine();
                if("ERROR".equals(result)){notice(c,"未更新，请检查名称或发言人是否仍有效");return;}
                JSONObject book=new JSONObject(result);
                if(!snapshot.getString("scope").equals(book.getString("scope")))throw new IOException();
                NoteStore.IO.execute(()->{
                    try{
                        accept(c,book);
                        if("incorrect".equals(op))SpeechLog.setSpeaker(c,row,value);
                        else notice(c,"rename".equals(op)?"已更新关联消息的发言人":"已撤回学习，原话保留");
                    }catch(Exception e){notice(c,"请重新连接电脑同步发言人");}
                });
            }catch(Exception e){notice(c,"未确认修改，请连接配对电脑后重试");}
        },"speaker-edit").start();
    }
}
