package xyz.easydrop.receive;
import android.app.*;
import android.content.*;
import android.net.Uri;
import android.os.*;
import android.provider.MediaStore;
import android.webkit.MimeTypeMap;
import java.io.*;
import java.net.*;
import java.security.MessageDigest;
import java.util.Locale;
import org.json.*;

public class Receive extends Service {
    // 服务地址（含 /drop），首次打开时由用户填写，存在 prefs 的 "base" 里
    static volatile String BASE="";
    static final String API="/api/phone/";
    volatile boolean active;
    volatile HttpURLConnection current;
    Thread worker;
    SharedPreferences prefs;
    NotificationManager manager;
    String token;
    public IBinder onBind(Intent i){return null;}
    static HttpURLConnection connect(String path,String token)throws IOException{
        HttpURLConnection c=(HttpURLConnection)new URL(BASE+path).openConnection();
        c.setInstanceFollowRedirects(false);c.setUseCaches(false);
        c.setConnectTimeout(15000);c.setReadTimeout(60000);
        c.setRequestProperty("User-Agent","EasyDrop-Android/1");
        if(token!=null)c.setRequestProperty("Authorization","Bearer "+token);
        return c;
    }
    static String read(HttpURLConnection c)throws IOException{
        try(InputStream in=c.getInputStream();ByteArrayOutputStream out=new ByteArrayOutputStream()){
            byte[] b=new byte[8192];int n;while((n=in.read(b))!=-1)out.write(b,0,n);
            return out.toString("UTF-8");
        }finally{c.disconnect();}
    }
    Notification notice(String text,Uri uri,String type){
        Intent open=uri==null?new Intent(this,Home.class):new Intent(Intent.ACTION_VIEW).setDataAndType(uri,type).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        PendingIntent tap=PendingIntent.getActivity(this,0,open,PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        return new Notification.Builder(this,uri==null?"listen":"received")
            .setSmallIcon(android.R.drawable.stat_sys_download_done)
            .setContentTitle(uri==null?"EasyDrop":"EasyDrop · 已保存到下载")
            .setContentText(text).setContentIntent(tap).setOngoing(uri==null).setAutoCancel(uri!=null)
            .setOnlyAlertOnce(true).setShowWhen(uri!=null).build();
    }
    void state(String s){
        if(active&&!s.equals(prefs.getString("status",""))){
            prefs.edit().putString("status",s).apply();manager.notify(1,notice(s,null,null));
        }
    }
    public int onStartCommand(Intent i,int flags,int id){
        if(active)return START_STICKY;
        prefs=getSharedPreferences("drop",0);token=prefs.getString("token",null);BASE=prefs.getString("base","");
        if(token==null||BASE.isEmpty()||!prefs.getBoolean("enabled",false)){stopSelf();return START_NOT_STICKY;}
        manager=getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel("listen","自动接收",NotificationManager.IMPORTANCE_LOW));
        manager.createNotificationChannel(new NotificationChannel("received","已收到文件",NotificationManager.IMPORTANCE_DEFAULT));
        startForeground(1,notice("正在连接…",null,null));active=true;
        worker=new Thread(this::listen);worker.start();return START_STICKY;
    }
    public void onDestroy(){
        active=false;if(worker!=null)worker.interrupt();
        HttpURLConnection c=current;if(c!=null)new Thread(c::disconnect).start();
        super.onDestroy();
    }
    void listen(){
        int delay=2;
        boolean first=true;
        while(active){
            try{
                // 第一次不等待，立刻确认连通，状态马上显示「已开启」；之后用长连接等新文件
                current=connect(API+(first?"pending":"pending?wait=true"),token);
                if(current.getResponseCode()==401){
                    // 只有密钥仍是当前配置时才清除：重新配置的瞬间，旧连接拿旧密钥被拒属正常，不能删掉新配置
                    if(token!=null&&token.equals(prefs.getString("token",null)))
                        prefs.edit().remove("token").putBoolean("enabled",false).apply();
                    state("授权已失效，请在设置页重新一键配置");stopSelf();return;
                }
                first=false;
                JSONArray items=new JSONArray(read(current));
                if(!active)return;
                boolean failed=false;
                for(int k=0;k<items.length()&&active;k++){
                    try{save(items.getJSONObject(k));}catch(Exception e){failed=true;}
                }
                if(failed)throw new IOException();
                state("自动接收已开启");delay=2;
            }catch(Exception e){
                state("网络或保存失败，正在重试");
                try{Thread.sleep(delay*1000L);}catch(InterruptedException stop){return;}
                delay=Math.min(delay*2,60);
            }
        }
    }
    void save(JSONObject obj)throws Exception{
        String id=obj.getString("id");
        if(!id.matches("[A-Za-z0-9_-]+"))throw new IOException();
        String name=obj.getString("name").replace('/','_').replace((char)92,'_');
        if(name.equals(".")||name.equals("..")||name.isEmpty())name="file";
        String type=MimeTypeMap.getSingleton().getMimeTypeFromExtension(name.substring(name.lastIndexOf('.')+1).toLowerCase(Locale.ROOT));
        if(type==null)type="application/octet-stream";
        ContentResolver resolver=getContentResolver();
        String journal="saved:"+id;
        if(!prefs.contains(journal) && "text".equals(obj.optString("kind"))){
            current=connect(API+"file/"+id,token);
            String text=read(current);
            byte[] bytes=text.getBytes("UTF-8");
            StringBuilder digest=new StringBuilder();
            for(byte b:MessageDigest.getInstance("SHA-256").digest(bytes))
                digest.append(String.format(Locale.ROOT,"%02x",b&255));
            if(!active||bytes.length!=obj.getLong("size")||!digest.toString().equals(obj.getString("sha256")))
                throw new IOException();
            ClipData clip=ClipData.newPlainText("EasyDrop",text);
            PersistableBundle extras=new PersistableBundle();
            extras.putBoolean("android.content.extra.IS_SENSITIVE",true);
            clip.getDescription().setExtras(extras);
            getSystemService(ClipboardManager.class).setPrimaryClip(clip);
            if(!prefs.edit().putString(journal,"clipboard").commit())throw new IOException();
            manager.notify("clipboard",3,new Notification.Builder(this,"received")
                .setSmallIcon(android.R.drawable.stat_sys_download_done).setContentTitle("EasyDrop · 文字已复制")
                .setContentText("长按输入框即可粘贴").setAutoCancel(true).build());
        }else if(!prefs.contains(journal)){
            state("正在接收 · "+name);
            ContentValues values=new ContentValues();
            values.put(MediaStore.MediaColumns.DISPLAY_NAME,name);
            values.put(MediaStore.MediaColumns.MIME_TYPE,type);
            values.put(MediaStore.MediaColumns.RELATIVE_PATH,Environment.DIRECTORY_DOWNLOADS+"/EasyDrop");
            values.put(MediaStore.MediaColumns.IS_PENDING,1);
            Uri uri=resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI,values);
            if(uri==null)throw new IOException();
            boolean published=false;
            try{
                MessageDigest hash=MessageDigest.getInstance("SHA-256");
                long size=0;long expected=obj.getLong("size");
                current=connect(API+"file/"+id,token);
                try(InputStream stream=current.getInputStream(); OutputStream out=resolver.openOutputStream(uri)){
                    byte[] buf=new byte[131072];int n;
                    while((n=stream.read(buf))!=-1){
                        size+=n;if(!active||size>expected)throw new IOException();
                        hash.update(buf,0,n);out.write(buf,0,n);
                    }
                }finally{current.disconnect();}
                StringBuilder hex=new StringBuilder();
                for(byte b:hash.digest())hex.append(String.format(Locale.ROOT,"%02x",b&255));
                if(size!=expected||!hex.toString().equals(obj.getString("sha256")))throw new IOException();
                values.clear();values.put(MediaStore.MediaColumns.IS_PENDING,0);
                if(resolver.update(uri,values,null,null)!=1)throw new IOException();
                published=true;
                if(!prefs.edit().putString(journal,uri.toString()).commit())throw new IOException();
                manager.notify(id,2,notice(name,uri,type));
            }finally{if(!published)resolver.delete(uri,null,null);}
        }
        current=connect(API+"ack/"+id,token);current.setRequestMethod("POST");
        try{
            int code=current.getResponseCode();
            if(code!=200&&code!=404)throw new IOException();
            prefs.edit().remove(journal).apply();
        }finally{current.disconnect();}
    }
}
