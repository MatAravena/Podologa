import { Injectable, inject } from '@angular/core';
import { HttpClient, HttpParams } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';

export type EstadoCita = 'pendiente' | 'confirmada' | 'completada' | 'cancelada';

export interface CitaAdmin {
  id: number;
  fecha: string;            // "YYYY-MM-DD"
  hora: string;             // "HH:MM:SS"
  duracion: number;
  estado: EstadoCita;
  paciente_nombre: string;
  paciente_email: string | null;
  paciente_telefono: string | null;
  servicio_nombre: string | null;
  precio_final: number | null;
  paciente_confirmo: boolean | null;
  confirmacion_48h_enviada: boolean;
  confirmacion_24h_enviada: boolean;
  sincronizada_calendar: boolean;
}

export interface CitasFiltro {
  desde?: string;           // "YYYY-MM-DD"
  hasta?: string;           // "YYYY-MM-DD"
  estado?: EstadoCita;
}

@Injectable({ providedIn: 'root' })
export class CitasService {
  private readonly http = inject(HttpClient);
  private readonly base = environment.apiUrl;

  /** GET /admin/citas — appointments for the admin agenda */
  listar(filtro: CitasFiltro = {}): Observable<CitaAdmin[]> {
    let params = new HttpParams();
    if (filtro.desde)  params = params.set('desde', filtro.desde);
    if (filtro.hasta)  params = params.set('hasta', filtro.hasta);
    if (filtro.estado) params = params.set('estado', filtro.estado);
    return this.http.get<CitaAdmin[]>(`${this.base}/admin/citas`, { params });
  }

  /** PATCH /citas/{id}/estado — also removes the Calendar event when cancelling */
  cambiarEstado(id: number, estado: EstadoCita): Observable<{ estado: EstadoCita; google_event_id: string | null }> {
    return this.http.patch<{ estado: EstadoCita; google_event_id: string | null }>(
      `${this.base}/citas/${id}/estado`, { estado });
  }

  /** POST /admin/citas/{id}/sync-calendar — create/update the Calendar event now */
  sincronizar(id: number): Observable<{ sincronizada_calendar: boolean }> {
    return this.http.post<{ sincronizada_calendar: boolean }>(
      `${this.base}/admin/citas/${id}/sync-calendar`, {});
  }
}
