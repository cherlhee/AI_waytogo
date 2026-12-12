import sys
import json
import csv
import math
import re
from pathlib import Path
from PyQt5 import QtWidgets as W, QtCore as C
from targets import COMPANIES, DEVICES, pairs
COMPANY_NAMES={'C00063':'유진제지','C00075':'대구정밀','C00088':'남양금속','C00110':'삼성공업','C00118':'협성테크','C00136':'대신','C00153':'에스티텍스','P0082':'신명하이텍','P0328':'태창공업 성주공장','P0351':'배터리솔루션즈'}
ROOT=Path(__file__).resolve().parent
class Dashboard(W.QWidget):
    def __init__(self):
        super().__init__();self.setWindowTitle('MEGACOM Historical Backfill');self.resize(850,600);self.jobs={};self.stopping=set();self.management=None;self.preview=None;self.lstm_queue=[];self.lstm_failures=[];self.lstm_stopping=False;self.lstm_total=0;self.lstm_success=0;self.parallel_scope=None;self.sequence=None
        layout=W.QVBoxLayout(self);form=W.QFormLayout();layout.addLayout(form)
        self.company=W.QComboBox();self.company.addItems(['ALL',*COMPANIES]);form.addRow('Company',self.company)
        self.start_date=W.QDateEdit(C.QDate(2026,12,1));self.end_date=W.QDateEdit(C.QDate(2026,12,1))
        for label,w in [('Start date',self.start_date),('End date (inclusive)',self.end_date)]:w.setCalendarPopup(True);w.setDisplayFormat('yyyy-MM-dd');form.addRow(label,w)
        self.device=W.QComboBox();self.device.addItems(['ALL',*DEVICES]);form.addRow('Device',self.device)
        self.batch=W.QSpinBox();self.batch.setRange(1,10000);self.batch.setValue(500);form.addRow('Batch size',self.batch)
        self.ig=W.QSpinBox();self.ig.setRange(0,10000);self.ig.setValue(0);form.addRow('LSTM IG every N predictions (0=off)',self.ig)
        self.analysis_only=W.QRadioButton('분석 결과만 저장 (ai_analysis)')
        self.analysis_alarm=W.QRadioButton('분석 결과 및 알람 저장 (ai_analysis + ai_alarm)')
        self.analysis_only.setChecked(True)
        self.save_modes=W.QButtonGroup(self)
        self.save_modes.addButton(self.analysis_only);self.save_modes.addButton(self.analysis_alarm)
        modes=W.QVBoxLayout();modes.addWidget(self.analysis_only);modes.addWidget(self.analysis_alarm)
        form.addRow('RULE / LSTM 저장 모드',modes)
        form.addRow('Save mode',W.QLabel('Always overwrite (RULE / LSTM)'))
        self.delete_only=W.QRadioButton('분석 결과만 삭제 (ai_analysis)')
        self.delete_both=W.QRadioButton('분석 결과 및 알람 삭제 (ai_analysis + ai_alarm)')
        self.delete_only.setChecked(True)
        self.delete_modes=W.QButtonGroup(self)
        self.delete_modes.addButton(self.delete_only);self.delete_modes.addButton(self.delete_both)
        dm=W.QVBoxLayout();dm.addWidget(self.delete_only);dm.addWidget(self.delete_both)
        form.addRow('삭제 모드',dm)
        self.log=W.QPlainTextEdit();self.log.setReadOnly(True)
        self.buttons={}
        for key in ('rule','cf','lstm'):
            row=W.QHBoxLayout();start=W.QPushButton(('RULE: Analyze and save' if key=='rule' else ('Start LSTM (60 min)' if key=='lstm' else 'Start '+key.upper())));stop=W.QPushButton('Stop '+key.upper());stop.setEnabled(False);row.addWidget(start);row.addWidget(stop);layout.addLayout(row);self.buttons[key]=(start,stop)
            start.clicked.connect(lambda _,k=key:self.run(k));stop.clicked.connect(lambda _,k=key:self.stop(k))
        self.buttons['cf'][0].setEnabled(False);self.buttons['cf'][0].setText('CF disabled');self.buttons['cf'][0].setToolTip('CF is disabled in this UI')
        row=W.QHBoxLayout();self.parallel_start=W.QPushButton('Start RULE → LSTM');self.parallel_stop=W.QPushButton('Stop RULE + LSTM');self.parallel_start.clicked.connect(self.run_parallel);self.parallel_stop.clicked.connect(self.stop_parallel);row.addWidget(self.parallel_start);row.addWidget(self.parallel_stop);layout.addLayout(row);self.refresh_parallel();layout.addWidget(W.QLabel('RULE / LSTM: 저장 모드 선택 적용 / 알람 제외 조건 5가지'));layout.addWidget(W.QLabel('LSTM: PyTorch / 60 min / ai_lstm_r (overwrite)'));layout.addWidget(self.log)
        row=W.QHBoxLayout();self.sync_start=W.QPushButton('Sync LSTM 902');self.sync_stop=W.QPushButton('Stop Sync 902');self.sync_stop.setEnabled(False);self.buttons['sync']=(self.sync_start,self.sync_stop);self.sync_start.clicked.connect(lambda:self.run_sync());self.sync_stop.clicked.connect(lambda:self.stop('sync'));row.addWidget(self.sync_start);row.addWidget(self.sync_stop);layout.insertLayout(layout.count()-1,row)
        row=W.QHBoxLayout();self.query=W.QPushButton('Count source / analysis');self.delete=W.QPushButton('Delete selected results (period)');self.delete.setEnabled(False)
        row.addWidget(self.query);row.addWidget(self.delete);self.stats=W.QPushButton("LSTM Statistics");row.addWidget(self.stats);self.stats.clicked.connect(lambda:self.show_statistics());self.factors=W.QPushButton("Temperature Factor Analysis");row.addWidget(self.factors);self.factors.clicked.connect(lambda:self.show_statistics(True));layout.insertLayout(layout.count()-1,row)
        log_row=W.QHBoxLayout();log_row.addWidget(W.QLabel("Log"));log_row.addStretch(1)
        self.clear_log=W.QPushButton("Clear Log");self.clear_log.setToolTip("Clear displayed logs only");self.clear_log.clicked.connect(self.log.clear)
        log_row.addWidget(self.clear_log);layout.insertLayout(layout.count()-1,log_row)
        self.query.clicked.connect(self.count_analysis);self.delete.clicked.connect(self.delete_analysis)
        for w,signal in ((self.company,self.company.currentTextChanged),(self.start_date,self.start_date.dateChanged),(self.end_date,self.end_date.dateChanged),(self.device,self.device.currentTextChanged)):
            signal.connect(self.invalidate)
        self.delete_both.toggled.connect(self.refresh_delete)
        self.company.currentTextChanged.connect(self.update_devices)
    def show_statistics(self, factors=False):
        if self.management or self.jobs or self.sequence:return
        company,lo,hi,device=self.scope()
        if lo>hi:W.QMessageBox.warning(self,'Invalid settings','Check dates');return
        args=[str(ROOT/('lstm_factors.py' if factors else 'lstm_statistics.py')),'--comcode',company,'--start-date',lo,'--end-date',hi]
        if device!='ALL':args+=['--device-id',device]
        if factors:
            every,ok=W.QInputDialog.getInt(self,'IG sampling','Analyze every N predictions',self.ig.value() or 100,1,10000)
            if not ok:return
            high,ok=W.QInputDialog.getDouble(self,'High temperature','Predicted temperature threshold (C)',90,-100,300,1)
            if not ok:return
            args+=['--every',str(every),'--high',str(high),'--batch-size',str(self.batch.value())]
        p=C.QProcess(self);self.management=p;self.refresh_parallel();self.stats.setEnabled(False);self.factors.setEnabled(False);self.invalidate()
        p.setWorkingDirectory(str(ROOT));env=C.QProcessEnvironment.systemEnvironment();env.insert('PYTHONIOENCODING','utf-8');p.setProcessEnvironment(env)
        p.finished.connect(lambda code,status:self.statistics_finished(p,code,lo,hi,factors));p.start(sys.executable,args)
        if not p.waitForStarted(3000):self.statistics_finished(p,-1,lo,hi,factors)
    def statistics_finished(self,p,code,lo,hi,factors=False):
        if self.management is not p:return
        raw=bytes(p.readAllStandardOutput()).decode('utf-8',errors='replace');err=bytes(p.readAllStandardError()).decode('utf-8',errors='replace')
        self.management=None;self.refresh_parallel();self.stats.setEnabled(True);self.factors.setEnabled(True);p.deleteLater()
        try:
            if code!=0:raise ValueError(err or raw or f'exit={code}')
            data=json.loads(raw)
        except Exception as e:W.QMessageBox.warning(self,'Statistics error',str(e));return
        dlg=W.QDialog(self);dlg.setWindowTitle(f'{"Temperature Factor Analysis" if factors else "LSTM Statistics"} | {lo} ~ {hi}');dlg.resize(1200,650)
        layout=W.QVBoxLayout(dlg);tabs=W.QTabWidget();layout.addWidget(tabs)
        layout.addWidget(W.QLabel('IG relative to training mean | sampled predictions | C = model contribution, not causality' if factors else '60 min | input_time date | error = prediction - actual | N/A = no valid evaluation'))
        for name,rows in data.items():
            if not rows:continue
            for r in rows:
                if 'company' in r:r['company_name']=COMPANY_NAMES.get(r['company'],r['company'])
            keys=list(rows[0]);
            if 'company_name' in keys:keys.remove('company_name');keys.insert(keys.index('company')+1,'company_name')
            table=W.QTableWidget(len(rows),len(keys));table.setHorizontalHeaderLabels(keys);table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
            for i,r in enumerate(rows):
                for j,k in enumerate(keys):
                    v=r.get(k);item=W.QTableWidgetItem()
                    if isinstance(v,(int,float)):item.setData(C.Qt.DisplayRole,v)
                    else:item.setText('N/A' if v is None else str(v))
                    table.setItem(i,j,item)
            table.resizeColumnsToContents();table.setSortingEnabled(True);tabs.addTab(table,name)
        def export():
            if tabs.currentIndex()<0:return
            name=tabs.tabText(tabs.currentIndex());rows=data[name]
            path,_=W.QFileDialog.getSaveFileName(dlg,'Save statistics',name.replace(' / ','_')+'.csv','CSV (*.csv)')
            if not path:return
            try:
                with open(path,'w',encoding='utf-8-sig',newline='') as f:
                    writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
            except OSError as e:W.QMessageBox.warning(dlg,'Export error',str(e))
        btn=W.QPushButton('Export current tab (Excel CSV)');btn.clicked.connect(export);layout.addWidget(btn);dlg.exec_()
    def update_devices(self, company):
        self.device.clear();self.device.addItems(["ALL", *(DEVICES if company=="ALL" else COMPANIES[company])])
    def refresh_delete(self,*args):
        self.delete.setEnabled(bool(self.preview and not self.jobs and not self.management and (self.preview[1]>0 or (self.delete_both.isChecked() and self.preview[2]>0))))
    def invalidate(self,*args):
        self.preview=None;self.delete.setEnabled(False)
    def scope(self):
        return (self.company.currentText(),self.start_date.date().toString('yyyy-MM-dd'),self.end_date.date().toString('yyyy-MM-dd'),self.device.currentText())
    def count_analysis(self):
        self.invalidate();self.manage('count')
    def delete_analysis(self):
        if not self.preview or self.preview[0]!=self.scope() or self.jobs or self.management:return
        scope,n,alarms=self.preview
        both=self.delete_both.isChecked()
        if not (n or (both and alarms)):return
        detail=f'ai_analysis: {n} / ai_alarm: {alarms if both else 0} (delete counts)'
        warning='ALL matching rows in selected tables, including realtime records, will be deleted. Stop external writers first.'
        answer=W.QMessageBox.warning(self,'Confirm deletion',f'Company: {scope[0]}\nDates: {scope[1]} to {scope[2]}\nDevice: {scope[3]}\n{detail}\n{warning}\nContinue?',W.QMessageBox.Yes|W.QMessageBox.No,W.QMessageBox.No)
        if answer==W.QMessageBox.Yes:self.manage('delete',n,alarms if both else None)
    def manage(self,action,n=None,alarms=None):
        if self.jobs or self.management or self.sequence:return
        scope=self.scope();company,lo,hi,device=scope
        if not company or lo>hi:W.QMessageBox.warning(self,'Invalid settings','Check dates and company');return
        self.invalidate();self.query.setEnabled(False)
        args=[str(ROOT/'manage_analysis.py'),'--action',action,'--comcode',company,'--start-date',lo,'--end-date',hi]
        if device!='ALL':args+=['--device-id',device]
        if n is not None:args+=['--expected',str(n)]
        if alarms is not None:args+=['--delete-alarm','--expected-alarm',str(alarms)]
        p=C.QProcess(self);self.management=p;self.refresh_parallel();p.setWorkingDirectory(str(ROOT));p.setProcessChannelMode(C.QProcess.MergedChannels)
        p.finished.connect(lambda code,status:self.manage_finished(p,action,scope,code));p.start(sys.executable,args)
        if not p.waitForStarted(3000):self.manage_finished(p,action,scope,-1)
    def manage_finished(self,p,action,scope,code):
        if self.management is not p:return
        output=bytes(p.readAllStandardOutput()).decode('utf-8',errors='replace');self.log.appendPlainText(output or p.errorString());self.management=None;self.refresh_parallel();self.query.setEnabled(True)
        if code==0 and action=='count' and scope==self.scope():
            counts={}
            for line in output.splitlines():
                if line.startswith(('ai_analysis: ', 'ai_alarm: ')):
                    key,value=line.split(':',1);counts[key]=int(value)
            if 'ai_analysis' in counts and 'ai_alarm' in counts:
                self.preview=(scope,counts['ai_analysis'],counts['ai_alarm']);self.refresh_delete()
        p.deleteLater()
    def refresh_parallel(self):
        busy = bool(self.jobs or self.management or self.sequence or self.stopping)
        self.parallel_start.setEnabled(not busy)
        self.parallel_stop.setEnabled(bool(self.jobs or self.sequence) and not self.stopping)
        for k,(start,stop) in self.buttons.items():
            start.setEnabled(k!='cf' and not busy)
            stop.setEnabled(k in self.jobs and k not in self.stopping)
    def stop_parallel(self):
        self.log.appendPlainText('[RULE + LSTM] Stop requested')
        if self.sequence is not None:self.sequence['cancel']=True
        for k in list(self.jobs):self.stop(k)
    def run_parallel(self):
        if self.management or self.jobs or self.sequence:return
        company,lo,hi,device=self.scope()
        if lo>hi:return
        try:selected=pairs(company,None if device=='ALL' else device)
        except ValueError as e:W.QMessageBox.warning(self,'Invalid settings',str(e));return
        alarm=self.analysis_alarm.isChecked();overwrite=True
        if alarm or overwrite:
            answer=W.QMessageBox.warning(self,'Confirm RULE settings','Historical alarms may be sent by external software. Overwrite updates existing RULE and LSTM results including realtime records. Existing alarms are retained. Continue?',W.QMessageBox.Yes|W.QMessageBox.No,W.QMessageBox.No)
            if answer!=W.QMessageBox.Yes:return
        self.invalidate()
        self.sequence=dict(queue=list(selected),total=len(selected),ok=0,failed=0,cancel=False,base=['--start-date',lo,'--end-date',hi,'--batch-size',str(self.batch.value())],rule=(['--save-alarm'] if alarm else [])+(['--overwrite'] if overwrite else []),ig=str(self.ig.value()),metrics=[],missing=0)
        self.next_sequence()
    def next_sequence(self):
        q=self.sequence
        if q is None:return
        if q['cancel'] or not q['queue']:
            self.log.appendPlainText(f"[SEQUENCE] success={q['ok']} failed={q['failed']} pending={len(q['queue'])} stopped={q['cancel']}")
            self.sequence=None;self.refresh_parallel();return
        c,d=q['queue'].pop(0);q['current']=(c,d)
        self.log.appendPlainText(f"[SEQUENCE] {q['total']-len(q['queue'])}/{q['total']} {COMPANY_NAMES.get(c,c)} {c}/{d} RULE START")
        self.launch('rule',[str(ROOT/'rule_batch.py'),*q['base'],'--comcode',c,'--device-id',d,*q['rule']])
    def sequence_finished(self,k,code):
        q=self.sequence;c,d=q['current']
        if q['cancel']:
            self.next_sequence();return
        if k=='rule' and code==0:
            self.metric_buffer='';self.worker_metric=None
            self.log.appendPlainText(f'[SEQUENCE] {c}/{d} LSTM START (includes 902 sync)')
            self.launch('lstm',[str(ROOT/'lstm_batch.py'),*q['base'],'--comcode',c,'--device-id',d,'--explain-every',q['ig'],*(['--save-alarm'] if '--save-alarm' in q['rule'] else [])]);return
        if k=='lstm' and code==0:
            q['ok']+=1
            if self.worker_metric is not None:
                n,sa,ss=self.worker_metric;q['metrics'].append(self.worker_metric)
                self.log.appendPlainText(f'[LSTM] DEVICE METRICS {c}/{d} N={n} MAE={sa/n:.3f} C RMSE={math.sqrt(ss/n):.3f} C' if n else f'[LSTM] DEVICE METRICS {c}/{d} N=0 MAE=N/A RMSE=N/A')
            else:q['missing']+=1
        else:
            q['failed']+=1;q['missing']+=1
            self.log.appendPlainText(f'[SEQUENCE] FAILED {c}/{d} {k} exit={code}; remaining stages skipped')
        if not q['queue'] or q['queue'][0][0]!=c:
            n=sum(x[0] for x in q['metrics']);sa=sum(x[1] for x in q['metrics']);ss=sum(x[2] for x in q['metrics'])
            self.log.appendPlainText(f'[LSTM] COMPANY END {COMPANY_NAMES.get(c,c)} ({c})')
            self.log.appendPlainText(f'[LSTM] N={n} MAE={sa/n:.3f} C RMSE={math.sqrt(ss/n):.3f} C' if n else '[LSTM] N=0 MAE=N/A RMSE=N/A')
            if q['missing']:self.log.appendPlainText(f"[LSTM] PARTIAL metrics: {q['missing']} worker(s) missing")
            q['metrics']=[];q['missing']=0;self.log.appendPlainText('_'*80)
        C.QTimer.singleShot(0,self.next_sequence)
        self.refresh_parallel()
    def run_sync(self,scope=None):
        if self.jobs or self.management or self.sequence:return
        company,lo,hi,device,batch=scope or (*self.scope(),self.batch.value())
        if not company or lo>hi:return
        self.invalidate()
        args=[str(ROOT/'lstm_batch.py'),'--sync-902-only','--comcode',company,'--start-date',lo,'--end-date',hi,'--batch-size',str(batch)]
        if device!='ALL':args+=['--device-id',device]
        if self.analysis_alarm.isChecked():
            answer=W.QMessageBox.warning(self,'Confirm historical alarms','LSTM sync may insert historical alarms. External software may send them. Continue?',W.QMessageBox.Yes|W.QMessageBox.No,W.QMessageBox.No)
            if answer!=W.QMessageBox.Yes:return
            args+=['--save-alarm']
        self.launch('sync',args)
    def run(self,k):
        if k=='cf' or 'sync' in self.jobs:return
        if self.jobs or self.management or self.sequence:return
        self.invalidate()
        if self.start_date.date()>self.end_date.date() or not self.company.currentText():W.QMessageBox.warning(self,'Invalid settings','Check dates and company');return
        save_alarm = k in ('rule','lstm') and self.analysis_alarm.isChecked()
        if save_alarm:
            answer=W.QMessageBox.warning(self,'Confirm historical alarms','RULE / LSTM writes historical alarms to ai_alarm. The database default controls alarm_send_yn. External alarm software may send them. Continue?',W.QMessageBox.Yes|W.QMessageBox.No,W.QMessageBox.No)
            if answer!=W.QMessageBox.Yes:return
        overwrite = True
        if overwrite:
            answer=W.QMessageBox.warning(self,'Confirm overwrite','선택 기간의 기존 분석값(실시간 분석 포함)을 갱신합니다. 기존 알람은 유지하며 알람 저장 모드에서는 중복 방지 조건에 따라 신규 알람만 추가합니다. 외부 기록 프로그램을 중지한 후 진행하십시오.',W.QMessageBox.Yes|W.QMessageBox.No,W.QMessageBox.No)
            if answer!=W.QMessageBox.Yes:return
        args=[str(ROOT/f'{k}_batch.py'),'--start-date',self.start_date.date().toString('yyyy-MM-dd'),'--end-date',self.end_date.date().toString('yyyy-MM-dd'),'--comcode',self.company.currentText(),'--batch-size',str(self.batch.value())]
        if self.device.currentText()!='ALL':args+=['--device-id',self.device.currentText()]
        if save_alarm:args+=['--save-alarm']
        if k=='rule':args+=['--overwrite']
        if k=='rule':self.log.appendPlainText('[RULE] 저장 방식: '+('overwrite' if overwrite else 'overwrite'))
        if k=='rule':self.log.appendPlainText('[RULE] 저장 모드: '+('ai_analysis + ai_alarm' if save_alarm else 'ai_analysis only'))
        if k=='lstm':
            args+=['--explain-every',str(self.ig.value())]
            self.log.appendPlainText('[LSTM] PyTorch common model / 60 min / isolated workers / overwrite')
            selected=pairs(self.company.currentText(),None if self.device.currentText()=='ALL' else self.device.currentText())
            base=[str(ROOT/'lstm_batch.py'),'--start-date',self.start_date.date().toString('yyyy-MM-dd'),'--end-date',self.end_date.date().toString('yyyy-MM-dd'),'--batch-size',str(self.batch.value()),'--explain-every',str(self.ig.value())]
            if save_alarm:base+=['--save-alarm']
            self.lstm_queue=[(c,d,base+['--comcode',c,'--device-id',d]) for c,d in selected]
            self.lstm_total=len(selected);self.lstm_success=0;self.lstm_failures=[];self.lstm_stopping=False
            self.company_metrics=[];self.company_missing=0
            self.next_lstm();return
        self.launch(k,args)
    def next_lstm(self):
        if self.lstm_stopping or not self.lstm_queue:
            self.log.appendPlainText(f'[LSTM] summary success={self.lstm_success} failed={len(self.lstm_failures)} pending={len(self.lstm_queue)} stopped={self.lstm_stopping}')
            for failure in self.lstm_failures:self.log.appendPlainText('[LSTM] FAILED '+failure)
            self.lstm_queue=[];self.buttons['lstm'][0].setEnabled(True);self.buttons['lstm'][1].setEnabled(False);return
        c,d,args=self.lstm_queue.pop(0);self.lstm_current=f'{c}/{d}';self.metric_buffer='';self.worker_metric=None
        self.log.appendPlainText(f'[LSTM] [{self.lstm_total-len(self.lstm_queue)}/{self.lstm_total}] START {COMPANY_NAMES.get(c,c)} {self.lstm_current}')
        self.launch('lstm',args)
    def launch(self,k,args):
        p=C.QProcess(self);p.setWorkingDirectory(str(ROOT));p.setProcessChannelMode(C.QProcess.MergedChannels);env=C.QProcessEnvironment.systemEnvironment();env.insert('PYTHONUNBUFFERED','1');env.insert('PYTHONIOENCODING','utf-8');p.setProcessEnvironment(env)
        p.readyReadStandardOutput.connect(lambda:self.read(k,p));p.finished.connect(lambda code,status:self.finish(k,p,code if status==C.QProcess.NormalExit else -1));p.errorOccurred.connect(lambda err:self.log.appendPlainText(f'[{k}] {p.errorString()}'))
        self.jobs[k]=p;self.refresh_parallel();self.buttons[k][0].setEnabled(False);self.buttons[k][1].setEnabled(True);p.start(sys.executable,args)
        if not p.waitForStarted(3000):
            if p.state()!=C.QProcess.NotRunning:
                p.kill()
                if not p.waitForFinished(3000):
                    self.log.appendPlainText(f'[{k}] waiting for process termination');return
            self.finish(k,p,-1)
    def read(self,k,p):
        s=bytes(p.readAllStandardOutput()).decode('utf-8',errors='replace');
        if k=='lstm':
            self.metric_buffer+=s
            lines=self.metric_buffer.split('\n');self.metric_buffer=lines.pop()
            for line in lines:
                m=re.fullmatch(r'METRIC_TOTAL (\d+) (\S+) (\S+)',line.strip())
                if m:
                    try:
                        n,sa,ss=int(m[1]),float(m[2]),float(m[3])
                        if math.isfinite(sa) and math.isfinite(ss) and sa>=0 and ss>=0:self.worker_metric=(n,sa,ss)
                    except ValueError:pass
        if s.strip():self.log.appendPlainText(f'[{k.upper()}] {s.rstrip()}')
    def finish(self,k,p,code):
        if self.jobs.get(k) is not p or p.state()!=C.QProcess.NotRunning:return
        self.read(k,p);self.jobs.pop(k);self.stopping.discard(k);self.buttons[k][0].setEnabled(True);self.buttons[k][1].setEnabled(False);self.log.appendPlainText(f'[{k}] exit={code}');p.deleteLater()
        if self.sequence is not None:
            self.sequence_finished(k,code);return
        if k=='lstm':
            if not self.lstm_stopping:
                if code==0:self.lstm_success+=1
                else:self.lstm_failures.append(f'{self.lstm_current} exit={code}')
            if not self.lstm_stopping:
                if code==0 and self.worker_metric is not None:
                    self.company_metrics.append(self.worker_metric)
                    n,sa,ss=self.worker_metric
                    self.log.appendPlainText(f'[LSTM] DEVICE METRICS {self.lstm_current} N={n} MAE={sa/n:.3f} C RMSE={math.sqrt(ss/n):.3f} C' if n else f'[LSTM] DEVICE METRICS {self.lstm_current} N=0 MAE=N/A RMSE=N/A')
                else:self.company_missing+=1
            company=self.lstm_current.split('/',1)[0]
            if not self.lstm_stopping and (not self.lstm_queue or self.lstm_queue[0][0]!=company):
                n=sum(x[0] for x in self.company_metrics);sa=sum(x[1] for x in self.company_metrics);ss=sum(x[2] for x in self.company_metrics)
                self.log.appendPlainText(f'[LSTM] COMPANY END {COMPANY_NAMES.get(company,company)} ({company})')
                self.log.appendPlainText(f'[LSTM] N={n} MAE={sa/n:.3f} C RMSE={math.sqrt(ss/n):.3f} C' if n else '[LSTM] N=0 MAE=N/A RMSE=N/A')
                if self.company_missing:self.log.appendPlainText(f'[LSTM] PARTIAL metrics: {self.company_missing} worker(s) missing')
                self.company_metrics=[];self.company_missing=0
                self.log.appendPlainText('_'*80)
            self.next_lstm()
        if k=='rule' and code!=0:self.parallel_scope=None
        if k=='lstm' and (self.lstm_stopping or self.lstm_failures):self.parallel_scope=None
        if not self.jobs and self.parallel_scope:
            scope=self.parallel_scope;self.parallel_scope=None;self.run_sync(scope)
        self.refresh_parallel()
    def stop(self,k):
        p=self.jobs.get(k)
        if not p or k in self.stopping:return
        self.parallel_scope=None
        if self.sequence is not None:self.sequence['cancel']=True
        if k=='lstm':self.lstm_stopping=True
        self.stopping.add(k);self.buttons[k][1].setEnabled(False);self.refresh_parallel()
        p.terminate();C.QTimer.singleShot(2000,lambda:self.kill_if_active(k,p))
    def kill_if_active(self,k,p):
        if self.jobs.get(k) is p and p.state()!=C.QProcess.NotRunning:p.kill()
    def closeEvent(self,e):
        if self.management:
            e.ignore();return
        self.lstm_stopping=True;self.parallel_scope=None
        if self.sequence is not None:self.sequence['cancel']=True
        for p in list(self.jobs.values()):p.kill();p.waitForFinished(2000)
        if self.jobs:e.ignore();return
        e.accept()
if __name__=='__main__':
    app=W.QApplication(sys.argv);w=Dashboard();w.show();sys.exit(app.exec_())
