import sys, codecs, csv, json, shutil
from batch_results_io import read_snapshot, find_logs, batch_entries, snapshot_from_entry
from pathlib import Path
from datetime import datetime
from PyQt5 import QtWidgets as W, QtCore as C, uic
from matplotlib.figure import Figure
from matplotlib import rcParams
rcParams.update({"font.weight": "bold", "axes.labelweight": "bold", "axes.titleweight": "bold"})
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
ROOT = Path(__file__).resolve().parent
H = (10,30,60,120)
T = (80,85,90)

class TrainingWindow(W.QMainWindow):
    def __init__(self):
        super().__init__()
        uic.loadUi(str(ROOT/'training.ui'), self)
        self.process = None
        self.jobs = []; self.batch_active = False; self.batch_rows = []; self.batch_index = 0
        self.model_dir = None
        self.run_log = []
        self.run_settings = {}
        self.loss, self.pred, self.results, self.curves = {}, {}, {}, {}
        self.csv_info = None
        self.available_columns = None
        self.cmbHumidity.setCurrentIndex(1)
        self.txtLog.setMaximumBlockCount(20000)
        self.tableResult.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
        self.tableResult.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.axes = []
        for layout in (self.lossLayout,self.predictionLayout):
            fig = Figure(facecolor='#142137', tight_layout=True)
            canvas = FigureCanvasQTAgg(fig)
            layout.addWidget(canvas)
            self.axes.append((fig.add_subplot(111),canvas))
        self.timer = C.QTimer(self)
        self.timer.timeout.connect(self.draw)
        self.btnStart.clicked.connect(self.start)
        self.btnStop.clicked.connect(self.stop)
        self.btnCSV.clicked.connect(self.csv)
        self.btnClear.clicked.connect(self.txtLog.clear)
        self.cmbModel.currentIndexChanged.connect(self.setup)
        self.cmbHumidity.currentIndexChanged.connect(self.humidity)
        self.btnSaveLog.clicked.connect(self.save_log)
        self.btnSaveResults.clicked.connect(self.save_results)
        self.btnUploadResults.clicked.connect(self.upload_results)
        self.btnOpenFolder.clicked.connect(self.open_folder)
        self.btnSaveResults.setEnabled(False); self.btnOpenFolder.setEnabled(False)
        self.btnLoadData.clicked.connect(self.check_data)
        self.cmbViewHorizon.currentIndexChanged.connect(self.refresh_view)
        self.btnEvalModel.clicked.connect(self.pick_model)
        self.setup(); self.humidity(); self.draw(); self.status('READY')
    def log(self,s):
        self.txtLog.appendPlainText(f'[{datetime.now():%H:%M:%S}] {s}')
    def status(self,s):
        self.trainingStatus.setText('● '+s); self.statusbar.showMessage(s)
    def humidity(self,*_):
        self.chk_io048.setEnabled(self.cmbHumidity.currentIndex()!=2 and (self.available_columns is None or 'io048' in self.available_columns))
        if self.cmbHumidity.currentIndex()==2: self.chk_io048.setChecked(False)
    def pick_model(self):
        p,_=W.QFileDialog.getOpenFileName(self,"CF model JSON",str(ROOT),"JSON (*.json)")
        if p: self.txtEvalModel.setText(p)
    def setup(self,*_):
        cf=self.cmbModel.currentText()!='LSTM'
        for w in (self.spinEpoch,self.spinBatch,self.spinSequence): w.setEnabled(not cf)
        for t in T: getattr(self,f'chk{t}').setEnabled(cf)
        ev=self.cmbModel.currentText() in ('CF Point F1 Evaluation','CF Classification F1 Evaluation')
        self.evalRow.setVisible(ev)
        self.cmbEvalScope.setEnabled(self.cmbModel.currentText()=='CF Classification F1 Evaluation')
        if self.cmbModel.currentText()=='CF Point F1 Evaluation': self.cmbEvalScope.setCurrentIndex(1)
        elif self.cmbModel.currentText()=='CF Classification F1 Evaluation': self.cmbEvalScope.setCurrentIndex(0)
        cl=self.cmbModel.currentText().startswith('CF Classification')
        self.groupLoss.setTitle('04  Validation Threshold / F1' if cl else '04  Training Loss')
        self.groupPrediction.setTitle('05  Test Confusion Matrix' if cl else '05  Actual / Predicted Temperature')
        self.spinLR.setEnabled(not ev and not self.cmbModel.currentText().startswith('CF Classification'))
        self.cmbHumidity.setEnabled(not ev)
        self.groupFeatures.setEnabled(not ev)
        self.loss.clear(); self.pred.clear(); self.results.clear(); self.curves.clear()
        self.model_dir = None
        self.btnSaveResults.setEnabled(False); self.btnOpenFolder.setEnabled(False)
        self.refresh_view()
    def selected_horizon(self):
        return H[self.cmbViewHorizon.currentIndex()]
    def refresh_view(self, *_):
        h=self.selected_horizon()
        cf=self.cmbModel.currentText()!='LSTM'
        self.rows={(h,t):i for i,t in enumerate(T if cf else (None,))}
        ev=self.cmbModel.currentText() in ('CF Point F1 Evaluation','CF Classification F1 Evaluation')
        ev=ev or self.cmbModel.currentText()=='CF Classification Training'
        headers=['Horizon','Target','TP','TN','FP','FN','Precision','Recall','F1'] if ev else ['Horizon','Target','MAE','RMSE','R²','Precision','Recall','F1']
        self.tableResult.setColumnCount(len(headers)); self.tableResult.setHorizontalHeaderLabels(headers)
        self.tableResult.clearContents(); self.tableResult.setRowCount(len(self.rows))
        for (h,t),i in self.rows.items():
            self.cell(i,0,f'{h} min'); self.cell(i,1,t if t else '-')
            for c,v in enumerate(self.results.get((h,t),()),2 if ev else 5 if cf else 2): self.cell(i,c,v)
        header = self.tableResult.horizontalHeader()
        for c, name in enumerate(headers):
            header.setSectionResizeMode(c, W.QHeaderView.ResizeToContents if name in ('Precision', 'Recall', 'F1') else W.QHeaderView.Stretch)
        self.tableResult.setMinimumHeight(150 if cf else 95)
        self.draw()
    def cell(self,r,c,v):
        header = self.tableResult.horizontalHeaderItem(c)
        if header and header.text() in ('Precision', 'Recall', 'F1'):
            try:
                value = float(v)
                v = f'{value:.4f}' if __import__('math').isfinite(value) else 'N/A'
            except (ValueError, TypeError):
                v = 'N/A' if str(v).strip().upper() in ('N/A', 'NA', 'NONE', '') else v
        item=W.QTableWidgetItem(str(v))
        item.setToolTip(str(v))
        item.setTextAlignment(C.Qt.AlignCenter)
        self.tableResult.setItem(r,c,item)
    def csv(self):
        paths,_=W.QFileDialog.getOpenFileNames(self,'CSV',str(ROOT),'CSV (*.csv)')
        if not paths: return
        self.jobs=[]; seen=set(); union=set()
        for path in paths:
            self.txtCSV.setText(path)
            if not self.check_data(): continue
            key=self.csv_info[1:3]
            if key in seen:
                self.log(f'Duplicate device skipped: {key} / {path}'); continue
            seen.add(key)
            cols=set(self.available_columns)
            self.jobs.append((self.csv_info,cols))
            union.update(cols)
        if not self.jobs:
            self.txtCSV.clear(); return
        self.available_columns=union
        for w in self.groupFeatures.findChildren(W.QCheckBox):
            f=w.objectName()[4:]; available=self.feature_available(f,union)
            w.setEnabled(available); w.setChecked(available)
        self.humidity()
        self.txtCSV.setText(self.jobs[0][0][0] if len(self.jobs)==1 else f'{len(self.jobs)} CSV / individual training')
        self.log(f'Selected {len(self.jobs)} unique devices')
    @staticmethod
    def feature_available(f,cols):
        deps={'temp_rise_5min':{'io003'},'current_avg':{'io007','io008','io009'},'current_unbalance':{'io007','io008','io009'},'voltage_avg':{'io004','io005'}}
        return deps.get(f,{f}) <= cols
    def check_data(self):
        self.csv_info = None
        p = Path(self.txtCSV.text().strip())
        if not p.is_file() or p.suffix.lower() != '.csv':
            self.log('CSV 파일을 선택하세요.'); return False
        try:
            import pandas as pd
            df = None
            for encoding in ('utf-8-sig', 'cp949', 'euc-kr'):
                try:
                    for header in (0, 1):
                        candidate = pd.read_csv(p, encoding=encoding, header=header, low_memory=False,
                            usecols=lambda c: str(c).strip().lower() in ('input_time','_time','timestamp','datetime','deviceid','device_id','comcode','custcd','gatewaycd') or str(c).strip().lower().startswith('io'))
                        candidate.columns = candidate.columns.str.strip().str.lower()
                        candidate = candidate.rename(columns={k:v for k,v in {'custcd':'comcode','gatewaycd':'deviceid','device_id':'deviceid'}.items() if v not in candidate.columns})
                        if any(c in candidate for c in ('input_time','_time','timestamp','datetime')):
                            df = candidate; break
                    if df is not None: break
                except UnicodeDecodeError: continue
            if df is None: raise ValueError('CSV 시간 컬럼을 찾을 수 없습니다.')
            col = next(c for c in ('input_time','_time','timestamp','datetime') if c in df)
            raw = df[col].astype('string').str.strip()
            zoned = raw.str.contains(r'(?:Z|[+-]\d{2}:?\d{2})$', case=False, regex=True, na=False)
            dt = pd.to_datetime(raw.where(~zoned), format='mixed', errors='coerce')
            if zoned.any(): dt.loc[zoned] = pd.to_datetime(raw[zoned], utc=True, format='mixed', errors='coerce').dt.tz_convert('Asia/Seoul').dt.tz_localize(None)
            if dt.notna().sum() == 0: raise ValueError('유효한 시간 데이터가 없습니다.')
            dc = next((c for c in ('deviceid','device_id') if c in df), None)
            ids = df[dc].dropna().astype(str).str.strip().str.upper().unique() if dc else []
            if len(ids) > 1: raise ValueError('한 설비의 CSV 파일만 업로드하세요.')
            if not len(ids): raise ValueError('CSV 설비 코드 없음 (deviceId/GatewayCd)')
            device = str(ids[0])
            companies = df['comcode'].dropna().astype(str).str.strip().unique() if 'comcode' in df else []
            if len(companies) > 1: raise ValueError('한 회사의 CSV 파일만 업로드하세요.')
            if not len(companies): raise ValueError('CSV 업체 코드 없음 (comcode/custCd)')
            company = str(companies[0]).strip().upper()
            self.available_columns = set(df.columns)
            deps = {'temp_rise_5min': {'io003'}, 'current_avg': {'io007','io008','io009'}, 'current_unbalance': {'io007','io008','io009'}, 'voltage_avg': {'io004','io005'}}
            missing = []
            for w in self.groupFeatures.findChildren(W.QCheckBox):
                f = w.objectName()[4:]
                available = deps.get(f, {f}) <= self.available_columns
                w.setEnabled(available)
                w.setChecked(available)
                if not available: missing.append(f)
            self.humidity()
            self.log('누락 특징: '+(', '.join(missing) or '없음'))
            self.csv_info = (str(p.resolve()), company, device, dt.min().strftime('%Y-%m-%d'), dt.max().strftime('%Y-%m-%d'))
            self.log(f'CSV: {p.name} / {company} / {device} / {self.csv_info[3]} ~ {self.csv_info[4]}')
            return True
        except Exception as e:
            self.log(f'CSV ERROR: {e}'); return False
    def save_log(self):
        p,_=W.QFileDialog.getSaveFileName(self,'Save log',str(ROOT/'training.log'),'Log (*.log)')
        if p:
            try: Path(p).write_text(self.txtLog.toPlainText(),encoding='utf-8')
            except OSError as e: self.log(str(e))
    def export_results(self, dest):
        dest=Path(dest); dest.mkdir(parents=True,exist_ok=True)
        def write_csv(name, header, rows):
            with (dest/name).open('w',encoding='utf-8-sig',newline='') as f:
                w=csv.writer(f); w.writerow(header); w.writerows(rows)
        (dest/'training_log.txt').write_text('\n'.join(self.run_log),encoding='utf-8')
        (dest/'training_settings.json').write_text(json.dumps(self.run_settings,ensure_ascii=False,indent=2),encoding='utf-8')
        cf=self.run_settings.get('model')=='cf'
        snapshot={'version':1,'mode':self.cmbModel.currentText(),'settings':self.run_settings,'results':[[h,t,list(v)] for (h,t),v in self.results.items()],'loss':self.loss,'pred':self.pred,'curves':[[h,t,v] for (h,t),v in self.curves.items()]}
        (dest/'ui_results.json').write_text(json.dumps(snapshot,ensure_ascii=False,indent=2),encoding='utf-8')
        if self.run_settings.get('model') in ('cf point f1 evaluation','cf classification f1 evaluation','cf classification training'):
            write_csv('ui_f1_metrics.csv',['horizon_min','target_c','tp','tn','fp','fn','precision','recall','f1'],[(h,t,*v) for (h,t),v in sorted(self.results.items()) if len(v)==7])
            write_csv('threshold_curves.csv',['horizon_min','target_c','threshold','f1'],[(h,t,*v) for (h,t),rows in self.curves.items() for v in rows])
            return
        write_csv('performance.csv',['horizon_min','target_c']+(['precision','recall','f1'] if cf else ['mae','rmse','r2']),[(h,t,*v) for (h,t),v in sorted(self.results.items())])
        graphs=dest/'graphs'; graphs.mkdir(exist_ok=True)
        for h in sorted(set(self.loss)|set(self.pred)):
            for kind,rows,labels in [('loss',self.loss.get(h,[]),('Train','Validation')),('prediction',self.pred.get(h,[]),('Actual','Predicted'))]:
                if not rows: continue
                if kind=='loss':
                    write_csv(f'loss_{h}min.csv',['epoch','loss','val_loss'],rows); x,y,z=zip(*rows)
                else:
                    write_csv(f'prediction_display_{h}min.csv',['sample','actual','predicted'],[(i,*v) for i,v in enumerate(rows,1)]); y,z=zip(*rows); x=range(1,len(rows)+1)
                fig=Figure(figsize=(9,4),tight_layout=True); ax=fig.add_subplot(111)
                ax.plot(x,y,label=labels[0]); ax.plot(x,z,'--',label=labels[1]); ax.set_title(f'{h} min {kind}'); ax.set_xlabel('Epoch' if kind=='loss' else 'Displayed sample'); ax.set_ylabel('Loss' if kind=='loss' else 'Temperature (C)'); ax.legend(prop={"weight":"bold"}); ax.grid(alpha=.25)
                fig.savefig(graphs/f'{kind}_{h}min.png',dpi=150)
    def show_batch_results(self, entries):
        dialog=W.QDialog(self); dialog.setWindowTitle('Batch training results'); dialog.resize(1100,550)
        layout=W.QVBoxLayout(dialog); table=W.QTableWidget(len(entries),7)
        table.setHorizontalHeaderLabels(['CSV / equipment','Company','Device','Mode','Status','Models','Reason'])
        table.setSelectionBehavior(W.QAbstractItemView.SelectRows); table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        for i,r in enumerate(entries):
            for j,k in enumerate(('file','company','device','mode','display_status','count','reason')):
                v=str(r.get(k) or ''); item=W.QTableWidgetItem(v); item.setToolTip(v); table.setItem(i,j,item)
        table.horizontalHeader().setSectionResizeMode(W.QHeaderView.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True); layout.addWidget(table)
        buttons=W.QDialogButtonBox(W.QDialogButtonBox.Ok|W.QDialogButtonBox.Cancel); layout.addWidget(buttons)
        buttons.accepted.connect(dialog.accept); buttons.rejected.connect(dialog.reject); table.cellDoubleClicked.connect(lambda *_:dialog.accept()); table.selectRow(0)
        if dialog.exec_()!=W.QDialog.Accepted or table.currentRow()<0: return
        r=entries[table.currentRow()]; d=snapshot_from_entry(r)
        self.cmbModel.setCurrentIndex(self.cmbModel.findText(d['mode'])); self.setup()
        self.results=d['results']; self.curves=d['curves']; self.pred=d['pred']; self.run_log=r['lines']; self.run_settings={'comcode':r.get('company'),'device_id':r.get('device')}
        self.model_dir=None; self.txtLog.setPlainText('\n'.join(r['lines'])); self.log(str(r.get('file'))+' | '+r['display_status']+' | '+r['count']+' | '+r['reason'])
        self.status(r['display_status']); self.progressBar.setValue(0); self.refresh_view()

    def upload_results(self):
        if self.process or self.batch_active: return
        folder=W.QFileDialog.getExistingDirectory(self,'Select models or batch_logs folder',str(ROOT/'models' if (ROOT/'models').is_dir() else ROOT))
        if not folder: return
        dest=Path(folder)
        try:
            entries=batch_entries(dest)
            if entries: self.show_batch_results(entries); return
            if not any((dest/n).exists() for n in ('ui_results.json','metadata.json','cf_classification_metrics.csv','performance.csv','ui_f1_metrics.csv')):
                candidates=sorted({p.parent for pattern in ('ui_results.json','metadata.json','cf_classification_metrics.csv','cf_11_model.json','performance.csv','training_log.txt') for p in dest.rglob(pattern)})
                if candidates:
                    choices=[str(p.relative_to(dest)) for p in candidates]
                    choice,ok=W.QInputDialog.getItem(self,'Select training result','Result folder',choices,0,False)
                    if not ok: return
                    dest=dest/choice
            settings=json.loads((dest/'training_settings.json').read_text(encoding='utf-8-sig')) if (dest/'training_settings.json').is_file() else {}
            logs=(dest/'training_log.txt').read_text(encoding='utf-8-sig').splitlines() if (dest/'training_log.txt').is_file() else []
            results,loss,pred,curves={},{},{},{}
            mode={'cf':'CF Regression Training','lstm':'LSTM','cf classification training':'CF Classification Training','cf classification f1 evaluation':'CF Classification F1 Evaluation','cf point f1 evaluation':'CF Point F1 Evaluation'}.get(settings.get('model'))
            if (dest/'ui_results.json').is_file():
                d=json.loads((dest/'ui_results.json').read_text(encoding='utf-8-sig'))
                mode=d['mode']; settings=d.get('settings',settings)
                results={(int(h),None if t is None else int(t)):v for h,t,v in d['results']}
                loss={int(h):v for h,v in d.get('loss',{}).items()}; pred={int(h):v for h,v in d.get('pred',{}).items()}; curves={(int(h),int(t)):v for h,t,v in d.get('curves',[])}
            elif (dest/'metadata.json').exists() or (dest/'cf_classification_metrics.csv').exists():
                logs=logs or find_logs(dest,ROOT)
                d=read_snapshot(dest,logs); mode=d['mode']; settings=d['settings']
                results={(int(h),int(t)):v for h,t,v in d['results']}
                pred={int(h):v for h,v in d['pred'].items()}; curves={(int(h),int(t)):v for h,t,v in d['curves']}
            else:
                # Recover historical protocol records without running a model.
                for line in logs:
                    a=line.split()
                    if not a: continue
                    try:
                        if a[0]=='F1_RESULT': results[int(a[1]),int(a[2])]=a[3:10]; mode=mode or 'CF Classification Training'
                        elif a[0]=='CF_RESULT': results[int(a[1]),int(a[2])]=a[3:6]; mode=mode or 'CF Regression Training'
                        elif a[0]=='LSTM_RESULT': results[int(a[1]),None]=a[2:5]; mode=mode or 'LSTM'
                        elif a[0]=='LOSS': loss.setdefault(int(a[1]),[]).append(tuple(map(float,a[2:5])))
                        elif a[0]=='PRED': pred.setdefault(int(a[1]),[]).append(tuple(map(float,a[2:4])))
                        elif a[0]=='CF_CURVE': curves.setdefault((int(a[1]),int(a[2])),[]).append(tuple(map(float,a[3:5])))
                    except (ValueError,IndexError): continue
                for name in ('ui_f1_metrics.csv','cf_classification_metrics.csv','performance.csv','metrics.csv'):
                    f=dest/name
                    if not f.is_file(): continue
                    with f.open(encoding='utf-8-sig',newline='') as stream:
                        for row in csv.DictReader(stream):
                            r={k.strip().lower():v for k,v in row.items() if k}
                            h=r.get('horizon_min',r.get('horizon')); t=r.get('target_c',r.get('target'))
                            if not h: continue
                            try: key=(int(float(h)),int(float(t)) if t and t.lower()!='nan' else None)
                            except ValueError: continue
                            if 'f1' in r:
                                full=all(k in r for k in ('tp','tn','fp','fn'))
                                cols=['tp','tn','fp','fn','precision','recall','f1'] if full else ['precision','recall','f1']
                                mode=mode or ('CF Classification Training' if full else 'CF Regression Training')
                                if mode in ('CF Classification Training','CF Classification F1 Evaluation','CF Point F1 Evaluation') and not full: continue
                            elif 'mae' in r: cols=['mae','rmse','r2']; mode=mode or 'LSTM'
                            else: continue
                            results.setdefault(key,[r.get(k) or 'N/A' for k in cols])
                for h in H:
                    for name,cache,cols in [(f'loss_{h}min.csv',loss,('epoch','loss','val_loss')),(f'prediction_display_{h}min.csv',pred,('actual','predicted'))]:
                        if h in cache or not (dest/name).is_file(): continue
                        with (dest/name).open(encoding='utf-8-sig',newline='') as stream: cache[h]=[tuple(float(r[k]) for k in cols) for r in csv.DictReader(stream)]
            if not results and not pred: raise ValueError('No saved performance results found.')
            index=self.cmbModel.findText(mode or '')
            if index<0: raise ValueError('Unknown saved model type: '+str(mode))
            self.cmbModel.setCurrentIndex(index); self.setup()
            self.results,self.loss,self.pred,self.curves=results,loss,pred,curves
            self.run_settings=settings; self.run_log=logs; self.model_dir=dest
            self.txtLog.setPlainText('\n'.join(logs)); self.btnOpenFolder.setEnabled(True)
            self.btnSaveResults.setEnabled(False)
            self.progressBar.setValue(0); self.status('RESULTS LOADED')
            available=sorted({h for h,t in results if h in H})
            if available: self.cmbViewHorizon.setCurrentIndex(H.index(available[0]))
            self.refresh_view(); self.log(f'Loaded saved results: {dest} (no training or evaluation)')
        except Exception as e: W.QMessageBox.warning(self,'Upload results',str(e))
    def save_results(self):
        if self.process or not self.model_dir: return
        folder=W.QFileDialog.getExistingDirectory(self,'Select export folder',str(ROOT))
        if not folder: return
        try:
            self.export_results(self.model_dir)
            dest=Path(folder)/f"{self.run_settings.get('company', 'legacy')}_{self.model_dir.parent.parent.name}_{self.model_dir.parent.name}_{self.model_dir.name}"
            shutil.copytree(self.model_dir,dest)
            self.log(f'Exported: {dest}')
        except Exception as e: W.QMessageBox.warning(self,'Save results',str(e))
    def open_folder(self):
        if self.model_dir: C.QUrl.fromLocalFile(str(self.model_dir)); __import__('PyQt5.QtGui',fromlist=['QDesktopServices']).QDesktopServices.openUrl(C.QUrl.fromLocalFile(str(self.model_dir)))
    def start(self):
        if self.process or self.batch_active: return
        if len(self.jobs)>1 and self.txtCSV.text()==f'{len(self.jobs)} CSV / individual training':
            if self.cmbModel.currentText()!='CF Classification Training':
                self.log('Multi-device batch currently supports CF Classification only.'); return
            self.batch_features=[w.objectName()[4:] for w in self.groupFeatures.findChildren(W.QCheckBox) if w.isChecked()]
            if not self.batch_features or not any(getattr(self,f'chk{h}').isChecked() for h in H) or not any(getattr(self,f'chk{t}').isChecked() for t in T):
                self.log('Invalid training settings'); return
            if not (ROOT/'train_cf_classification.py').is_file():
                self.log('Missing train_cf_classification.py'); return
            self.batch_active=True; self.batch_index=0; self.batch_rows=[]; self.stopped=False
            self.batch_label=self.txtCSV.text(); self.next_job(); return
        self.start_one()
    def next_job(self):
        while self.batch_index<len(self.jobs):
            self.csv_info, self.available_columns=self.jobs[self.batch_index]
            self.txtCSV.setText(self.csv_info[0])
            self.log(f'Batch {self.batch_index+1}/{len(self.jobs)}: {self.csv_info[1:3]}')
            for w in self.groupFeatures.findChildren(W.QCheckBox):
                f=w.objectName()[4:]; available=self.feature_available(f,self.available_columns)
                w.setEnabled(available); w.setChecked(available and f in self.batch_features)
            self.humidity()
            self.start_one()
            if self.process: return
            self.record_job('SKIPPED',None); self.batch_index+=1
        self.end_batch()
    def record_job(self,status,code):
        info=self.jobs[self.batch_index][0]
        self.batch_rows.append([info[1],info[2],info[0],status,code,str(self.model_dir or '')])
    def end_batch(self):
        dest=ROOT/'models'/('batch_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.csv')
        try:
            dest.parent.mkdir(parents=True,exist_ok=True)
            with dest.open('w',encoding='utf-8-sig',newline='') as f:
                w=csv.writer(f); w.writerow(['company','device','csv','status','exit_code','model_dir']); w.writerows(self.batch_rows)
            self.log(f'Batch report: {dest}')
        except OSError as e: self.log(str(e))
        self.batch_active=False; self.txtCSV.setText(self.batch_label)
        self.available_columns=set().union(*(cols for _,cols in self.jobs))
        for w in self.groupFeatures.findChildren(W.QCheckBox):
            f=w.objectName()[4:]; available=self.feature_available(f,self.available_columns)
            w.setEnabled(available); w.setChecked(available and f in self.batch_features)
        self.running(False)
        self.status('STOPPED' if self.stopped else 'BATCH FINISHED - CHECK REPORT')
        if not self.stopped: self.progressBar.setValue(100)
    def start_one(self):
        if self.process: return
        if not self.csv_info or self.csv_info[0] != str(Path(self.txtCSV.text().strip()).resolve()):
            if not self.check_data(): return
        _, company, device, start_date, end_date = self.csv_info
        model=self.cmbModel.currentText().lower(); source='csv'
        if model=='cf regression training': model='cf'
        cl=model=='cf classification training'
        clev=model=='cf classification f1 evaluation'
        features=[w.objectName()[4:] for w in self.groupFeatures.findChildren(W.QCheckBox) if w.isChecked() and (self.available_columns is None or w.objectName()[4:] not in ('io044','io045','io046','io048') or w.objectName()[4:] in self.available_columns)]
        horizons=[str(h) for h in H if getattr(self,f'chk{h}').isChecked()]
        thresholds=[str(t) for t in T if getattr(self,f'chk{t}').isChecked()]
        mode=('actual','mean','exclude')[self.cmbHumidity.currentIndex()]
        if mode=='exclude': features=[f for f in features if f!='io048']
        ev=model=='cf point f1 evaluation' or clev
        if ev and (not thresholds or not Path(self.txtEvalModel.text()).is_file()): self.log('Select temperature JSON and thresholds'); return
        if not features or not horizons or not company or ((model=='cf' or cl) and not thresholds):
            self.log('Invalid training settings'); return
        script=ROOT/('evaluate_cf_classification.py' if clev else 'evaluate_cf_f1.py' if ev else 'train_cf_classification.py' if cl else f'train_{model}.py')
        if not script.is_file(): self.log(f'Missing training script: {script}'); return
        args=['-u',str(script),'--comcode',company,'--device-id',device,'--source',source,'--start-date',start_date,'--end-date',end_date,'--features',','.join(features),'--horizons',','.join(horizons),'--humidity-mode',mode,'--learning-rate',str(self.spinLR.value())]
        if model=='cf': args+=['--thresholds',','.join(thresholds)]
        else: args+=['--epochs',str(self.spinEpoch.value()),'--batch-size',str(self.spinBatch.value()),'--sequence-length',str(self.spinSequence.value())]
        csv_path=Path(self.txtCSV.text().strip())
        if not csv_path.is_file() or csv_path.suffix.lower()!='.csv':
            self.log('학습용 CSV 파일을 먼저 선택하세요.'); return
        args+=['--csv-path',str(csv_path.resolve())]
        if cl:
            args=['-u',str(script),'--csv-path',str(csv_path.resolve()),'--device-id',device,'--comcode',company,'--start-date',start_date,'--end-date',end_date,'--features',','.join(features),'--horizons',','.join(horizons),'--thresholds',','.join(thresholds),'--humidity-mode',mode]
        if ev:
            test15=clev and self.cmbEvalScope.currentIndex()==0
            message=('학습에 사용한 동일 CSV와 동일 전처리 조건인지 확인하세요. 마지막 15%만 평가합니다. 기존 모델은 파일 일치 여부를 자동 확인할 수 없을 수 있습니다.' if test15 else '학습 및 검증에 사용하지 않은 별도 CSV 전체를 평가합니다. 계속하시겠습니까?')
            if W.QMessageBox.question(self,'Evaluation',message)!=W.QMessageBox.Yes: return
            args=['-u',str(script),'--csv-path',str(csv_path.resolve()),'--model-path',self.txtEvalModel.text(),'--device-id',device,'--comcode',company,'--start-date',start_date,'--end-date',end_date,'--horizons',','.join(horizons),'--thresholds',','.join(thresholds),'--sample-minutes',str(self.spinEvalInterval.value())]
            if clev: args+=['--evaluation-scope','test15' if test15 else 'full']
            if self.txtEvalDevice.text().strip(): args+=['--csv-device-value',self.txtEvalDevice.text().strip()]
        self.setup(); self.cmbViewHorizon.setCurrentIndex(H.index(int(horizons[0]))); self.progressBar.setValue(int(self.batch_index*100/len(self.jobs)) if self.batch_active else 0)
        self.run_log=[]; self.run_settings={'company':company,'device':device,'model':model,'arguments':args[2:],'started':datetime.now().isoformat()}
        self.buffer=''; self.decoder=codecs.getincrementaldecoder('utf-8')(errors='replace'); self.stopped=False
        p=self.process=C.QProcess(self); p.setWorkingDirectory(str(ROOT)); p.setProcessChannelMode(C.QProcess.MergedChannels)
        env=C.QProcessEnvironment.systemEnvironment(); env.insert('PYTHONIOENCODING','utf-8'); p.setProcessEnvironment(env)
        p.readyReadStandardOutput.connect(self.read); p.finished.connect(self.finished); p.errorOccurred.connect(self.error)
        self.running(True); self.status('EVALUATING' if ev else 'TRAINING'); self.timer.start(500); p.start(sys.executable,args)
    def running(self,b):
        self.btnStart.setEnabled(not b); self.btnStop.setEnabled(b); self.btnUploadResults.setEnabled(not b)
        self.groupData.setEnabled(not b); self.groupFeatures.setEnabled(not b)
        for w in [self.cmbModel,self.cmbHumidity,self.spinLR,self.spinEpoch,self.spinBatch,self.spinSequence]+[getattr(self,f'chk{x}') for x in H+T]: w.setEnabled(not b)
        self.evalRow.setEnabled(not b)
        if not b:
            ev=self.cmbModel.currentText() in ('CF Point F1 Evaluation','CF Classification F1 Evaluation')
            self.groupFeatures.setEnabled(not ev); self.spinLR.setEnabled(not ev and not self.cmbModel.currentText().startswith('CF Classification')); self.cmbHumidity.setEnabled(not ev)
            cf=self.cmbModel.currentText()!='LSTM'
            for w in (self.spinEpoch,self.spinBatch,self.spinSequence): w.setEnabled(not cf)
            for t in T: getattr(self,f'chk{t}').setEnabled(cf)
            self.humidity()
    def read(self):
        if not self.process: return
        self.buffer+=self.decoder.decode(bytes(self.process.readAllStandardOutput()))
        while '\n' in self.buffer:
            line,self.buffer=self.buffer.split('\n',1); self.parse(line.strip())
    def parse(self,line):
        if not line: return
        self.log(line); self.run_log.append(line); a=line.split()
        if line.startswith('Model directory: '):
            self.model_dir=Path(line.split(': ',1)[1]).resolve()
        try:
            if a[0]=='PROGRESS': self.progressBar.setValue(int((self.batch_index+max(0,min(100,int(a[1])))/100)*100/len(self.jobs)) if self.batch_active else max(0,min(100,int(a[1]))))
            elif a[0]=='LOSS': self.loss.setdefault(int(a[1]),[]).append(tuple(map(float,a[2:5])))
            elif a[0]=='PRED':
                d=self.pred.setdefault(int(a[1]),[]); d.append(tuple(map(float,a[2:4])))
            elif a[0]=='CF_CURVE':
                self.curves.setdefault((int(a[1]),int(a[2])),[]).append(tuple(map(float,a[3:5])))
            elif a[0]=='F1_RESULT':
                key=(int(a[1]),int(a[2])); self.results[key]=a[3:10]
                if key in self.rows: self.refresh_view()
            elif a[0] in ('CF_RESULT','LSTM_RESULT'):
                cf=a[0]=='CF_RESULT'; key=(int(a[1]),int(a[2]) if cf else None)
                vals=a[3:6] if cf else a[2:5]
                self.results[key]=[f'{float(v):.4f}' if v.upper()!='N/A' else v for v in vals]
                if key in self.rows: self.refresh_view()
        except (ValueError,IndexError): self.log('Invalid output format')
    def draw_threshold(self,ax,h):
        opts={}
        for line in self.run_log:
            a=line.split()
            if len(a)==6 and a[0]=='CF_OPT':
                try: opts[int(a[1]),int(a[2])]=(float(a[3]),float(a[4]),a[5])
                except ValueError: pass
        if self.model_dir:
            try:
                models=json.loads((self.model_dir/'cf_11_model.json').read_text(encoding='utf-8-sig'))['models']
                for t in T:
                    m=models.get(f'{h}min_{t}c',{})
                    if 'threshold' in m:
                        q=float(m['threshold']); rows=self.curves.get((h,t),[])
                        f=m.get('validation_f1',next((v for x,v in rows if abs(x-q)<1e-6),None))
                        if f is not None: opts[h,t]=(q,float(f),m.get('threshold_status','saved'))
            except (OSError,ValueError,KeyError,TypeError): pass
        for t in T:
            rows=self.curves.get((h,t),[])
            if not rows: continue
            vals=self.results.get((h,t),[]); test=vals[-3:] if len(vals)>=3 else ['N/A']*3
            def fmt(v):
                try: return f'{float(v):.4f}'
                except (ValueError,TypeError): return 'N/A'
            label=f'{t}C | Test P/R/F1: '+ '/'.join(map(fmt,test))
            opt=opts.get((h,t))
            if opt:
                q,f,status=opt; label+=f' | Th={q:.2f} Val={f:.4f}'
                if status=='recall_unmet': label+=' [Recall unmet]'
            else: label+=' | selected threshold unavailable'
            ax.plot(*zip(*sorted(rows)),label=label)
            if opt:
                ax.axvline(q,color='red',linestyle='--',alpha=.65)
                ax.scatter([q],[f],color='red',zorder=5)
        ax.set(xlim=(0,1),ylim=(0,1.05)); ax.set_xlabel('Threshold',color='white'); ax.set_ylabel('Validation F1',color='white')
        if ax.get_legend_handles_labels()[0]: ax.legend(fontsize=7,facecolor='#20334D',labelcolor='white',loc='best')
        else: ax.text(.5,.5,'No saved validation curve',transform=ax.transAxes,ha='center',color='white')

    def draw(self):
        for i,(ax,canvas) in enumerate(self.axes):
            ax.clear(); ax.set_facecolor('#0D192B'); ax.tick_params(colors='#FFFFFF', labelsize=11); ax.grid(alpha=.2)
            h=self.selected_horizon()
            if self.cmbModel.currentText().startswith('CF Classification'):
                if i==0:
                    self.draw_threshold(ax,h)
                else:
                    for j,t in enumerate(T):
                        vals=self.results.get((h,t),[])
                        if len(vals)>=4 and all(str(v).strip().lower() not in ('n/a','nan','none','') for v in vals[:4]):
                            ax.bar([j*5+k for k in range(4)],list(map(float,vals[:4])))
                    ax.set_xticks([j*5+k for j in range(3) for k in range(4)]); ax.set_xticklabels([f'{t} {k}' for t in T for k in ('TP','TN','FP','FN')],rotation=60,fontsize=10)
                ax.set_title(f'{h} min',color='#FFFFFF',fontsize=13); canvas.draw_idle(); continue
            if i==0 and self.cmbModel.currentText()=='CF Regression Training':
                self.draw_threshold(ax,h); ax.set_title(f'{h} min',color='white'); canvas.draw_idle(); continue
            for rows in [(self.loss if i==0 else self.pred).get(h,[])]:
                if not rows: continue
                cols=list(zip(*rows))
                if i==0: ax.plot(cols[0],cols[1],label=f'{h}m Train'); ax.plot(cols[0],cols[2],'--',label=f'{h}m Validation')
                else: ax.plot(cols[0],label=f'{h}m Actual'); ax.plot(cols[1],'--',label=f'{h}m Predicted')
            ax.set_xlabel('Epoch' if i==0 else 'Sample',color='#FFFFFF',fontsize=11); ax.set_ylabel('Loss' if i==0 else 'Temperature (°C)',color='#FFFFFF',fontsize=11)
            ax.set_title(f"{h} min" + (' - target time' if i==1 and self.cmbModel.currentText()=='CF Point F1 Evaluation' else ''), color="#FFFFFF", fontsize=13)
            if ax.lines: ax.legend(prop={"weight":"bold","size":11}, loc="upper right", facecolor="#20334D", labelcolor="#FFFFFF")
            else: ax.text(.5,.5,"No data",transform=ax.transAxes,ha="center",va="center",color="#FFFFFF")
            canvas.draw_idle()
    def stop(self):
        if self.process:
            self.stopped=True; p=self.process; self.status('STOPPING'); p.terminate(); C.QTimer.singleShot(3000,lambda: p.kill() if self.process is p else None)
    def error(self,e):
        if self.process: self.log(self.process.errorString())
        if e==C.QProcess.FailedToStart: self.finished(-1,C.QProcess.CrashExit)
    def finished(self,code,status):
        if not self.process: return
        self.read(); self.buffer+=self.decoder.decode(b'',final=True); self.parse(self.buffer.strip())
        ok=code==0 and status==C.QProcess.NormalExit and not self.stopped
        if ok and not self.batch_active: self.progressBar.setValue(100)
        self.status('COMPLETED' if ok else 'STOPPED' if self.stopped else 'FAILED'); self.draw(); self.reset()
        if self.model_dir and self.model_dir.is_dir():
            self.run_settings['exit_code']=code; self.run_settings['completed']=ok
            self.btnSaveResults.setEnabled(True); self.btnOpenFolder.setEnabled(True)
            try: self.export_results(self.model_dir); self.log(f'Results saved: {self.model_dir}')
            except Exception as e: self.log(f'[SAVE ERROR] {e}')
        if self.batch_active:
            state='STOPPED' if self.stopped else 'FAILED'
            if ok:
                try:
                    meta=json.loads((self.model_dir/'cf_11_model.json').read_text(encoding='utf-8'))
                    state='COMPLETE' if meta['complete'] else 'PARTIAL' if meta['models'] else 'NO_MODEL'
                except Exception: state='UNVERIFIED'
            self.record_job(state,code); self.batch_index+=1
            if self.stopped: self.end_batch()
            else: self.next_job()
    def reset(self):
        self.timer.stop(); p=self.process; self.process=None
        if p: p.deleteLater()
        self.running(False)
    def closeEvent(self,event):
        if self.process:
            if W.QMessageBox.question(self,'Exit','Stop training and exit?')!=W.QMessageBox.Yes: event.ignore(); return
            self.stopped=True; self.batch_active=False; self.process.kill(); self.process.waitForFinished(3000)
        event.accept()

if __name__=='__main__':
    app=W.QApplication(sys.argv); app.setStyle('Fusion'); window=TrainingWindow(); window.resize(1280, 800); window.show(); sys.exit(app.exec_())
