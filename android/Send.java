package xyz.easydrop.receive;
import android.app.*;
import android.content.*;
import android.database.Cursor;
import android.net.Uri;
import android.os.*;
import android.provider.OpenableColumns;
import android.widget.Toast;
import java.io.*;
import java.net.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;

// 系统分享菜单里的「发到电脑」「发到 iPad」：分享过来的文件或文字上传到 /send/phone/{目标}。
// 分享入口只负责收集内容，真正的上传交给前台服务，切走或锁屏也能传完。
public class Send extends Service {
    // 两个分享入口：标签不同，目标不同
    public static class ToPc extends Share { String target(){return "pc";} }
    public static class ToIpad extends Share { String target(){return "ipad";} }

    public abstract static class Share extends Activity {
        abstract String target();
        protected void onCreate(Bundle b){
            super.onCreate(b);
            SharedPreferences prefs=getSharedPreferences("drop",0);
            Intent in=getIntent();
            if(prefs.getString("send","").isEmpty()||prefs.getString("base","").isEmpty()){
                Toast.makeText(this,"请先在 EasyDrop 设置页点「一键配置」",Toast.LENGTH_LONG).show();
                startActivity(new Intent(this,Home.class));finish();return;
            }
            ArrayList<Uri> uris=new ArrayList<>();
            if(Intent.ACTION_SEND_MULTIPLE.equals(in.getAction())){
                ArrayList<Uri> list=in.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
                if(list!=null)uris.addAll(list);
            }else{
                Uri one=in.getParcelableExtra(Intent.EXTRA_STREAM);
                if(one!=null)uris.add(one);
            }
            CharSequence text=in.getCharSequenceExtra(Intent.EXTRA_TEXT);
            if(uris.isEmpty()&&(text==null||text.toString().trim().isEmpty())){
                Toast.makeText(this,"没有可发送的内容",Toast.LENGTH_SHORT).show();finish();return;
            }
            Intent job=new Intent(this,Send.class).putExtra("target",target());
            if(uris.isEmpty())job.putExtra("text",text.toString());
            else{
                // 把读取权限随 ClipData 一起转交给上传服务
                ClipData clip=ClipData.newRawUri("EasyDrop",uris.get(0));
                for(int i=1;i<uris.size();i++)clip.addItem(new ClipData.Item(uris.get(i)));
                job.setClipData(clip);job.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            }
            startForegroundService(job);
            Toast.makeText(this,"正在"+label(target()),Toast.LENGTH_SHORT).show();
            finish();
        }
    }

    static String label(String target){return "ipad".equals(target)?"发到 iPad":"发到电脑";}

    final ExecutorService queue=Executors.newSingleThreadExecutor();
    final AtomicInteger pending=new AtomicInteger();
    NotificationManager manager;
    public IBinder onBind(Intent i){return null;}

    public int onStartCommand(Intent in,int flags,int id){
        manager=getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel("send","发送",NotificationManager.IMPORTANCE_LOW));
        manager.createNotificationChannel(new NotificationChannel("sent","发送结果",NotificationManager.IMPORTANCE_DEFAULT));
        startForeground(10,progress("准备发送…",0,0));
        if(in==null){stopIfIdle();return START_NOT_STICKY;}
        String target=in.getStringExtra("target");
        String text=in.getStringExtra("text");
        ArrayList<Uri> uris=new ArrayList<>();
        ClipData clip=in.getClipData();
        if(clip!=null)for(int i=0;i<clip.getItemCount();i++)if(clip.getItemAt(i).getUri()!=null)uris.add(clip.getItemAt(i).getUri());
        pending.incrementAndGet();
        queue.execute(()->{
            try{upload(target,uris,text);}
            finally{pending.decrementAndGet();stopIfIdle();}
        });
        return START_NOT_STICKY;
    }

    void stopIfIdle(){if(pending.get()==0){stopForeground(STOP_FOREGROUND_REMOVE);stopSelf();}}

    Notification progress(String text,long done,long total){
        Notification.Builder b=new Notification.Builder(this,"send").setSmallIcon(android.R.drawable.stat_sys_upload)
            .setContentTitle("EasyDrop").setContentText(text).setOngoing(true).setOnlyAlertOnce(true);
        if(total>0)b.setProgress(1000,(int)(done*1000/total),false);else b.setProgress(0,0,true);
        return b.build();
    }

    void result(String title,String text){
        manager.notify("sent",(int)(System.currentTimeMillis()&0xffff),new Notification.Builder(this,"sent")
            .setSmallIcon(android.R.drawable.stat_sys_upload_done).setContentTitle(title).setContentText(text)
            .setAutoCancel(true).build());
    }

    String[] meta(Uri uri){
        String name=null;long size=-1;
        try(Cursor c=getContentResolver().query(uri,new String[]{OpenableColumns.DISPLAY_NAME,OpenableColumns.SIZE},null,null,null)){
            if(c!=null&&c.moveToFirst()){
                if(!c.isNull(0))name=c.getString(0);
                if(!c.isNull(1))size=c.getLong(1);
            }
        }catch(Exception ignored){}
        if(name==null||name.isEmpty())name=uri.getLastPathSegment();
        if(name==null||name.isEmpty())name="file";
        return new String[]{name.replace("\"","'").replace("\r","").replace("\n",""),String.valueOf(size)};
    }

    void upload(String target,List<Uri> uris,String text){
        SharedPreferences prefs=getSharedPreferences("drop",0);
        String what=uris.isEmpty()?"文字":uris.size()+" 个文件";
        HttpURLConnection c=null;
        try{
            long total=0;String[][] metas=new String[uris.size()][];
            for(int i=0;i<uris.size();i++){metas[i]=meta(uris.get(i));long s=Long.parseLong(metas[i][1]);total=(total<0||s<0)?-1:total+s;}
            String boundary="----EasyDrop"+System.nanoTime();
            c=(HttpURLConnection)new URL(prefs.getString("base","")+"/send/phone/"+target).openConnection();
            c.setInstanceFollowRedirects(false);c.setDoOutput(true);c.setRequestMethod("POST");
            c.setConnectTimeout(15000);c.setReadTimeout(600000);c.setChunkedStreamingMode(256*1024);
            c.setRequestProperty("Content-Type","multipart/form-data; boundary="+boundary);
            c.setRequestProperty("X-EasyDrop-Key",prefs.getString("send",""));
            c.setRequestProperty("User-Agent","EasyDrop-Android/1");
            long done=0,shown=-1;
            try(OutputStream out=new BufferedOutputStream(c.getOutputStream(),262144)){
                if(uris.isEmpty()){
                    out.write(("--"+boundary+"\r\nContent-Disposition: form-data; name=\"text\"\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n").getBytes("UTF-8"));
                    out.write(text.getBytes("UTF-8"));out.write("\r\n".getBytes("UTF-8"));
                }
                for(int i=0;i<uris.size();i++){
                    String type=getContentResolver().getType(uris.get(i));
                    if(type==null)type="application/octet-stream";
                    out.write(("--"+boundary+"\r\nContent-Disposition: form-data; name=\"files\"; filename=\""+metas[i][0]
                        +"\"\r\nContent-Type: "+type+"\r\n\r\n").getBytes("UTF-8"));
                    try(InputStream in=getContentResolver().openInputStream(uris.get(i))){
                        if(in==null)throw new IOException("读不到 "+metas[i][0]);
                        byte[] buf=new byte[131072];int n;
                        while((n=in.read(buf))!=-1){
                            out.write(buf,0,n);done+=n;
                            long step=total>0?done*100/total:done>>20;
                            if(step!=shown){shown=step;manager.notify(10,progress("正在"+label(target)+" · "+what,done,total));}
                        }
                    }
                    out.write("\r\n".getBytes("UTF-8"));
                }
                out.write(("--"+boundary+"--\r\n").getBytes("UTF-8"));
            }
            int code=c.getResponseCode();
            if(code==200)result("EasyDrop · 已"+label(target),what+"已上传，等待接收");
            else if(code==401)result("EasyDrop · 发送失败","发送密钥无效，请在设置页重新点「一键配置」");
            else if(code==413)result("EasyDrop · 发送失败","文件太大");
            else result("EasyDrop · 发送失败","服务器返回 "+code);
        }catch(Exception e){
            result("EasyDrop · 发送失败","网络错误："+e.getMessage());
        }finally{if(c!=null)c.disconnect();}
    }

    public void onDestroy(){queue.shutdown();super.onDestroy();}
}
