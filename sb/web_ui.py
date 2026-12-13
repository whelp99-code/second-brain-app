"""HTML template for the local Second Brain web console."""

from __future__ import annotations

from typing import Final

INDEX_HTML: Final = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Second Brain</title>
<style>
:root{font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:#1f2328;background:#f6f7f8}
body{max-width:980px;margin:0 auto;padding:24px}header{display:flex;justify-content:space-between;align-items:center;gap:12px}
section{background:#fff;border:1px solid #d8dee4;border-radius:14px;padding:18px;margin:16px 0;box-shadow:0 2px 8px #0000000a}
h1,h2{margin-top:0}input,textarea,select,button{font:inherit;border-radius:8px;border:1px solid #aeb7c2;padding:9px}
input,textarea{box-sizing:border-box;width:100%}select{box-sizing:border-box;max-width:100%}textarea{min-height:100px;resize:vertical}button{background:#24292f;color:#fff;cursor:pointer}
button.secondary{background:#fff;color:#24292f}.row{display:flex;gap:8px;align-items:center}.row>*{flex:1}.row button{flex:0 0 auto}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f6f8fa;border-radius:8px;padding:12px;min-height:40px}.muted{color:#66707b}
label{display:block;margin:8px 0 4px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px}
.dropzone{overflow-wrap:anywhere;border:2px dashed #8c959f;border-radius:12px;padding:28px;text-align:center;background:#f6f8fa;cursor:pointer}.dropzone.active{border-color:#0969da;background:#ddf4ff}
.navlink{display:inline-block;padding:6px 12px;border:1px solid #d8dee4;border-radius:8px;text-decoration:none;color:#0969da;background:#fff;font-size:13px}
</style>
</head>
<body>
<header><div><h1>Second Brain</h1><div class="muted">로컬 지식 엔진 운영 콘솔</div></div><div style="display:flex;align-items:center;gap:10px"><a class="navlink" href="/ops">운영·생태계 대시보드 (/ops)</a><div id="status" class="muted">상태 확인 중</div></div></header>
<section>
<h2>API 토큰</h2>
<div class="row"><input id="token" type="password" placeholder="SB_WEB_TOKEN 사용 시 입력"><button class="secondary" onclick="saveToken()">저장</button></div>
</section>
<section>
<h2>운영 준비 상태</h2>
<p id="readinessSummary" role="status">상태 확인 중</p>
<pre id="readinessDetails"></pre>
<p class="muted">백업·원장·처리 상태의 점검 결과입니다. 최근 실행 결과와 함께 확인하세요.</p>
</section>
<section>
<h2>처리 실패</h2>
<p id="failureSummary" role="status">상태 확인 중</p>
<pre id="failureDetails"></pre>
<h3>최근 단계 실행 이력</h3>
<p class="muted">개별 단계의 결과입니다. 마지막 단계의 성공은 전체 배치 성공을 의미하지 않습니다. 과거 실패는 복구 후에도 이력에 남습니다.</p>
<pre id="stageHistory"></pre>
<p class="muted">브리핑 재시도가 보류된 경우 원래 날짜와 입력을 복구해야 합니다. 현재 처리를 다시 실행해도 과거 실패의 복구를 보장하지 않습니다.</p>
</section>
<section>
<h2>기억 추가</h2>
<label for="title">제목</label><input id="title" placeholder="예: 계약 일정">
<label for="content">내용</label><textarea id="content" placeholder="기억할 내용을 입력하세요"></textarea>
<p><button id="rememberButton" onclick="remember()">기억하기</button> <button class="secondary" data-run-button onclick="runPipeline()">지금 처리</button></p>
<pre id="rememberResult" class="muted"></pre>
<label for="inboxPath">영수증 경로</label><div class="row"><input id="inboxPath" placeholder="inbox/....md"><button class="secondary" id="discardButton" onclick="discardInbox()">영수증 삭제</button></div>
<pre id="discardResult" class="muted"></pre>
</section>
<section>
<h2>파일 업로드</h2>
<div id="dropzone" class="dropzone">PDF·DOCX·HWPX·XLSX·Markdown·TXT·JSON·YAML 파일을 여기에 놓으세요</div>
<p><input id="fileInput" type="file" multiple accept=".pdf,.docx,.hwpx,.xlsx,.md,.txt,.json,.yaml"></p>
<p><button class="secondary" onclick="byId('fileInput').click()">파일 선택</button> <button data-run-button onclick="runPipeline()">업로드 후 지금 처리</button></p>
<pre id="uploadResult" class="muted"></pre>
</section>
<section>
<h2>처리 결과</h2>
<p id="runSummary" role="status">아직 이 화면에서 처리를 요청하지 않았습니다.</p>
<pre id="runResult"></pre>
</section>
<section>
<h2>검색</h2>
<div class="row"><input id="query" placeholder="검색어" onkeydown="if(event.key==='Enter')search()"><button onclick="search()">검색</button></div>
<div class="grid">
<div><label for="kind">종류</label><select id="kind"><option value="">전체</option><option value="wiki">Wiki</option><option value="daily">Daily</option><option value="conflicts">Conflicts</option></select></div>
<div><label for="searchStatus">상태</label><input id="searchStatus" placeholder="active / conflicted / resolved"></div>
</div>
<pre id="searchResult" class="muted"></pre>
<label for="pageId">페이지 ID</label><div class="row"><input id="pageId" placeholder="검색 결과의 page_id"><button class="secondary" onclick="readPage()">전체 열기</button><button class="secondary" id="forgetPageButton" onclick="forgetPage()">페이지 삭제</button></div>
<pre id="pageResult" class="muted"></pre>
<h3>기억 정정</h3>
<p class="muted">전체 열기로 현재 영수증을 받은 뒤 정정할 문장을 선택하세요. 삭제는 이 페이지의 기억과 관련 파생본·관리 백업을 지우고 재유입을 차단합니다.</p>
<label for="correctionRecord">정정할 문장</label><select id="correctionRecord" onchange="selectCorrection()"></select>
<label for="correctionContent">정정 내용</label><textarea id="correctionContent"></textarea>
<p><button id="correctPageButton" onclick="correctPage()">정정 저장</button></p>
<pre id="correctionResult" class="muted"></pre>
</section>
<section>
<h2>열린 충돌</h2>
<p><button class="secondary" onclick="loadConflicts()">새로고침</button></p>
<pre id="conflictResult" class="muted"></pre>
<div class="grid">
<div><label for="conflictId">충돌 ID</label><input id="conflictId"></div>
<div><label for="decision">결정</label><select id="decision"><option value="note">검토 메모</option><option value="keep-left">왼쪽 유지</option><option value="keep-right">오른쪽 유지</option></select></div>
</div>
<label for="resolutionNote">해결 메모</label><input id="resolutionNote" placeholder="사람이 확인한 근거">
<p><button onclick="resolveConflict()">해결 기록</button></p>
</section>
<section>
<h2>최근 변경</h2><p><button class="secondary" onclick="loadChanges()">7일 변경 조회</button></p><pre id="changeResult" class="muted"></pre>
</section>
<section>
<h2>소스·보존</h2><p><button class="secondary" onclick="loadGovernance()">상태 조회</button></p><pre id="governanceResult" class="muted"></pre>
</section>
<script>
const byId=(id)=>document.getElementById(id);
function authHeaders(){const token=localStorage.getItem('sb_token')||'';return {'Content-Type':'application/json',...(token?{'Authorization':'Bearer '+token}:{})}}
async function api(path,options={}){const response=await fetch(path,{...options,headers:{...authHeaders(),...(options.headers||{})}});const payload=await response.json();if(!response.ok)throw new Error((response.status===404?'404: ':'')+(payload.error||response.statusText));return payload}
function show(id,value){byId(id).textContent=typeof value==='string'?value:JSON.stringify(value,null,2)}
function saveToken(){localStorage.setItem('sb_token',byId('token').value);show('rememberResult','토큰을 이 브라우저에 저장했습니다.')}
async function loadReadiness(){try{const response=await fetch('/ready',{headers:authHeaders()});const data=await response.json();if(![200,503].includes(response.status)||!['ready','degraded'].includes(data.status))throw new Error('준비 상태 응답을 확인하지 못했습니다.');show('readinessSummary',data.status==='ready'?'운영 준비 점검 통과':'운영 준비 미완료 — 아래 항목을 확인하세요.');show('readinessDetails',data.reasons||[])}catch(error){show('readinessSummary','운영 준비 상태를 확인하지 못했습니다.');show('readinessDetails',error.message)}}
async function loadStatus(){try{const data=await api('/api/status');byId('status').textContent=data.status;show('stageHistory',data.recent_stages||[]);const failures=data.failures;byId('failureSummary').textContent=failures.total?'미해결 실패 '+failures.total+'건 (단계별: '+Object.entries(failures.by_stage).map(([stage,count])=>stage+' '+count+'건').join(', ')+')':'원장에 기록된 미해결 실패 없음';byId('failureDetails').textContent=failures.items.map(item=>item.stage+' · '+item.key+' · 시도 '+item.attempts+'회\\n'+(item.error||'오류 상세 없음')+(item.retry_hold_reason?'\\n재시도 보류: 원래 브리핑 입력을 복구해야 합니다.':'')).join('\\n\\n')+(failures.omitted?'\\n추가 '+failures.omitted+'건은 상세 목록에서 생략됐습니다.':'')}catch(error){byId('status').textContent=error.message;byId('failureSummary').textContent='실패 상태를 확인하지 못했습니다.';byId('failureDetails').textContent='';show('stageHistory','단계 이력을 확인하지 못했습니다.')}finally{await loadReadiness()}}
let remembering=false;
async function remember(){if(remembering)return;remembering=true;byId('rememberButton').disabled=true;const draft={title:byId('title').value,content:byId('content').value};show('rememberResult','저장 중…');try{const data=await api('/api/remember',{method:'POST',body:JSON.stringify(draft)});show('rememberResult',{message:'받은 편지함에 저장했습니다. 처리 대기 상태이며, 지금 처리 후 검색 결과를 확인하세요.',...data});if(data.inbox_path)byId('inboxPath').value=data.inbox_path;if(byId('title').value===draft.title&&byId('content').value===draft.content)byId('content').value=''}catch(error){show('rememberResult',error.message)}finally{remembering=false;byId('rememberButton').disabled=false}}
async function discardInbox(){show('discardResult','삭제 중…');try{const data=await api('/api/inbox-discard',{method:'POST',body:JSON.stringify({inbox_path:byId('inboxPath').value})});show('discardResult',data)}catch(error){show('discardResult',error.message)}}
let runningPipeline=false;
async function runPipeline(){
 if(runningPipeline)return;
 runningPipeline=true;
 document.querySelectorAll('[data-run-button]').forEach(button=>button.disabled=true);
 show('runSummary','처리 중…');show('runResult','');
 try{
  const data=await api('/api/run',{method:'POST',body:'{}'});
  const messages={ok:'이번 처리가 끝났습니다. 검색 결과와 미해결 실패를 확인하세요.',partial:'일부 처리에 실패했습니다. 처리 실패 목록을 확인하세요.',capped:'처리 한도에 도달했습니다. 남은 입력과 다음 처리 결과를 확인하세요.',failed:'처리에 실패했습니다. 아래 결과와 처리 실패 목록을 확인하세요.'};
  show('runSummary',data.already_running?'다른 처리가 실행 중입니다. 이번 요청은 새 처리를 시작하지 않았습니다.':messages[data.status]||'처리 상태를 판별하지 못했습니다. 아래 결과를 확인하세요.');
  show('runResult',data);
 }catch(error){show('runSummary','처리 결과를 확인하지 못했습니다.');show('runResult',error.message)}
 finally{await loadStatus();runningPipeline=false;document.querySelectorAll('[data-run-button]').forEach(button=>button.disabled=false)}
}
function readBase64(file){return new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',',2)[1]||'');reader.onerror=()=>reject(reader.error||new Error('파일 읽기 실패'));reader.readAsDataURL(file)})}
async function uploadFiles(files){const results=[];for(const file of files){try{const payload={filename:file.name,relative_path:file.webkitRelativePath||file.name,device_id:'mac-web',content_base64:await readBase64(file)};results.push(await api('/api/uploads',{method:'POST',body:JSON.stringify(payload)}))}catch(error){results.push({filename:file.name,error:error.message})}}show('uploadResult',results)}
let searchRequestId=0;
let pageRequestId=0;
let pageReceipt=null;
let pageRecords=[];
let editingPage=false;
function clearPageReceipt(){pageReceipt=null;pageRecords=[];byId('correctionRecord').replaceChildren()}
function selectCorrection(){const record=pageRecords.find(row=>row.record_id===byId('correctionRecord').value);if(record)byId('correctionContent').value=record.record_text}
async function search(){const requestId=++searchRequestId;pageRequestId++;clearPageReceipt();byId('pageId').value='';show('pageResult','');show('searchResult','검색 중…');try{const params=new URLSearchParams({q:byId('query').value});if(byId('kind').value)params.append('kind',byId('kind').value);if(byId('searchStatus').value)params.set('status',byId('searchStatus').value);const data=await api('/api/search?'+params.toString());if(requestId!==searchRequestId)return;show('searchResult',data);if(data.results&&data.results.length)byId('pageId').value=data.results[0].page_id}catch(error){if(requestId===searchRequestId)show('searchResult',error.message)}}
async function readPage(){const requestId=++pageRequestId;const pageId=byId('pageId').value;clearPageReceipt();show('pageResult','불러오는 중…');try{const data=await api('/api/pages/'+encodeURIComponent(pageId));if(requestId!==pageRequestId||byId('pageId').value!==pageId)return;show('pageResult',data);pageReceipt=data.receipt;pageRecords=data.records||[];for(const record of pageRecords){const option=document.createElement('option');option.value=record.record_id;option.textContent=record.record_text;byId('correctionRecord').append(option)}selectCorrection()}catch(error){if(requestId===pageRequestId&&byId('pageId').value===pageId)show('pageResult',error.message)}}
async function editPage(operation){
 if(editingPage)return;
 const output=operation==='correct'?'correctionResult':'pageResult';
 const pageId=byId('pageId').value;
 if(!pageReceipt||pageReceipt.page_id!==pageId){show(output,'전체 열기로 현재 페이지 영수증을 먼저 확인하세요.');return}
 const draft={receipt:pageReceipt,...(operation==='correct'?{record_id:byId('correctionRecord').value,content:byId('correctionContent').value}:{})};
 const requestId=++pageRequestId;
 editingPage=true;byId('correctPageButton').disabled=true;byId('forgetPageButton').disabled=true;
 show(output,operation==='correct'?'정정 중…':'삭제 중…');
 try{const data=await api('/api/pages/'+encodeURIComponent(pageId)+'/'+operation,{method:'POST',body:JSON.stringify(draft)});if(requestId===pageRequestId&&byId('pageId').value===pageId){show(output,data);clearPageReceipt();show('searchResult','검색을 다시 실행해 변경 결과를 확인하세요.');if(operation==='correct')show('pageResult','정정됐습니다. 전체 열기로 새 영수증을 확인하세요.')}}
 catch(error){if(requestId===pageRequestId&&byId('pageId').value===pageId)show(output,error.message)}
 finally{editingPage=false;byId('correctPageButton').disabled=false;byId('forgetPageButton').disabled=false}
}
async function forgetPage(){await editPage('forget')}
async function correctPage(){await editPage('correct')}
byId('pageId').addEventListener('input',()=>{pageRequestId++;clearPageReceipt();show('pageResult','')});
async function loadConflicts(){try{const data=await api('/api/conflicts');show('conflictResult',data);if(data.conflicts&&data.conflicts.length)byId('conflictId').value=data.conflicts[0].conflict_id}catch(error){show('conflictResult',error.message)}}
async function resolveConflict(){try{const id=byId('conflictId').value;const data=await api('/api/conflicts/'+encodeURIComponent(id)+'/resolve',{method:'POST',body:JSON.stringify({decision:byId('decision').value,note:byId('resolutionNote').value})});show('conflictResult',data);await loadConflicts()}catch(error){show('conflictResult',error.message)}}
async function loadChanges(){try{show('changeResult',await api('/api/changes?days=7'))}catch(error){show('changeResult',error.message)}}
async function loadGovernance(){try{const sources=await api('/api/sources');const retention=await api('/api/retention?summary=1');const metrics=await api('/api/metrics');show('governanceResult',{...sources,retention,metrics})}catch(error){show('governanceResult',error.message)}}
const dropzone=byId('dropzone');dropzone.addEventListener('dragover',(event)=>{event.preventDefault();dropzone.classList.add('active')});dropzone.addEventListener('dragleave',()=>dropzone.classList.remove('active'));dropzone.addEventListener('drop',(event)=>{event.preventDefault();dropzone.classList.remove('active');uploadFiles(event.dataTransfer.files)});dropzone.addEventListener('click',()=>byId('fileInput').click());byId('fileInput').addEventListener('change',(event)=>uploadFiles(event.target.files));
byId('token').value=localStorage.getItem('sb_token')||'';loadStatus();loadConflicts();loadGovernance();if(location.hash.startsWith('#fix=')){byId('content').value=decodeURIComponent(location.hash.slice(5));remember().then(()=>runPipeline());}else if(location.hash==='#run')runPipeline();
</script>
</body>
</html>
"""
