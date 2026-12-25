/** Settings: the files buyers can be given. */

import { Pages } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api, apiUrl, type FileInfo } from '../api';
import { ask, askFor } from '../box';
import { Button, describe, EmptyState, formatDate, Loading, Notice, useLoad } from '../ui';
import { size, uploadFile } from '../upload';

export function FileList() {
  const [result, reload] = useLoad(() => api<{ data: FileInfo[] }>('/files'));
  const [progress, setProgress] = useState<{ name: string; part: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const send = async (files: globalThis.FileList | null) => {
    setError(null);
    try {
      for (const file of Array.from(files ?? [])) {
        setProgress({ name: file.name, part: 0 });
        await uploadFile(file, (part) => setProgress({ name: file.name, part }));
      }
      reload();
    } catch (e) {
      setError(describe(e));
    } finally {
      setProgress(null);
    }
  };
  const act = (work: Promise<unknown>) => { setError(null); work.then(reload).catch((e) => setError(describe(e))); };
  const rename = async (f: FileInfo) => { const title = await askFor({ title: 'Rename', label: 'What buyers see it called', yes: 'Rename', value: f.title }); if (title) act(api(`/files/${f.id}`, 'PATCH', { title })); };
  const remove = async (f: FileInfo) => { if (await ask(`Delete ${f.title}?`, 'Delete it', 'Buyers can’t download it any more.')) act(api(`/files/${f.id}`, 'DELETE')); };
  return (
    <>
      <p class="muted small">Files buyers download, and samples in a product’s information. Finished files for one order are kept with the order.</p>
      {error && <Notice tone="error">{error}</Notice>}
      <label class="dropzone card" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); void send(e.dataTransfer?.files ?? null); }}>
        {progress ? <span role="status">Sending {progress.name}: {Math.round(progress.part * 100)}%</span> : <><strong>Drop files here, or choose them</strong>
          <input type="file" multiple onChange={(e) => { void send(e.currentTarget.files); e.currentTarget.value = ''; }} /></>}
      </label>
      <Loading result={result}>{() => result.state === 'ready' && (result.data.data.length === 0 ? <EmptyState title="No files yet" /> : (
        <Pages items={result.data.data} row={60}>{(shown) => <table class="table files-table">
          <thead><tr><th>File</th><th>Size</th><th /></tr></thead>
          <tbody>{shown.map((f) => (
            <tr key={f.id}>
              <td><strong class="one-line">{f.title}</strong><div class="muted small one-line">{f.filename !== f.title && `${f.filename} · `}{formatDate(f.created_at ?? null)}</div></td>
              <td class="small">{size(f.size)}</td>
              <td class="table__actions"><span class="row-actions">
                <a class="btn" href={apiUrl(`/files/${f.id}/download`)}>Download</a>
                <Button onClick={() => void rename(f)}>Rename</Button>
                <Button variant="danger" onClick={() => void remove(f)}>Delete</Button>
              </span></td>
            </tr>
          ))}</tbody>
        </table>}</Pages>
      ))}</Loading>
    </>
  );
}
