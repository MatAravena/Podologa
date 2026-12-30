import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  computed,
  inject,
  signal,
} from '@angular/core';
import { DatePipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule }   from '@angular/material/icon';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { Observable, catchError, of } from 'rxjs';

import { AdminAuthService } from '../admin-auth/admin-auth.service';
import { AdminNavbarComponent } from '../admin-auth/admin-navbar/admin-navbar.component';
import { CitasService, CitaAdmin, EstadoCita } from '../../services/citas/citas.service';

interface EstadoOpcion { value: EstadoCita | ''; label: string; }

@Component({
  selector: 'app-admin-citas',
  imports: [
    AdminNavbarComponent,
    DatePipe,
    MatButtonModule,
    MatIconModule,
    MatSnackBarModule,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './admin-citas.component.html',
  styleUrl:    './admin-citas.component.scss',
})
export class AdminCitasComponent implements OnInit {
  private readonly citasService = inject(CitasService);
  private readonly snack = inject(MatSnackBar);
  private readonly auth  = inject(AdminAuthService);

  readonly citas   = signal<CitaAdmin[]>([]);
  readonly loading = signal(true);
  /** Id of the cita with a request in flight (its buttons are disabled). */
  readonly busy    = signal<number | null>(null);

  // Filters — date/estado hit the backend; name filters client-side (instant).
  readonly desde  = signal('');
  readonly hasta  = signal('');
  readonly estado = signal<EstadoCita | ''>('');
  readonly nombre = signal('');

  readonly estados: EstadoOpcion[] = [
    { value: '',           label: 'Todos los estados' },
    { value: 'pendiente',  label: 'Pendiente' },
    { value: 'confirmada', label: 'Confirmada' },
    { value: 'completada', label: 'Completada' },
    { value: 'cancelada',  label: 'Cancelada' },
  ];

  /** Citas filtered by the live name search (matches nombre + apellido). */
  private readonly citasFiltradas = computed(() => {
    const q = this.nombre().trim().toLowerCase();
    if (!q) return this.citas();
    return this.citas().filter(c => c.paciente_nombre.toLowerCase().includes(q));
  });

  /** Group filtered appointments by date for the agenda view. */
  readonly citasPorDia = computed(() => {
    const groups = new Map<string, CitaAdmin[]>();
    for (const c of this.citasFiltradas()) {
      const arr = groups.get(c.fecha) ?? [];
      arr.push(c);
      groups.set(c.fecha, arr);
    }
    return [...groups.entries()].map(([fecha, citas]) => ({ fecha, citas }));
  });

  /** Whether any appointments remain after the name filter. */
  readonly hayResultados = computed(() => this.citasFiltradas().length > 0);

  ngOnInit(): void {
    this.load();
  }

  load(): void {
    this.loading.set(true);
    this.citasService.listar({
      desde:  this.desde()  || undefined,
      hasta:  this.hasta()  || undefined,
      estado: this.estado() || undefined,
    }).pipe(
      catchError(() => of([] as CitaAdmin[]))
    ).subscribe(list => {
      this.citas.set(list);
      this.loading.set(false);
    });
  }

  limpiarFiltros(): void {
    this.desde.set('');
    this.hasta.set('');
    this.estado.set('');
    this.nombre.set('');
    this.load();
  }

  completar(c: CitaAdmin): void {
    this.cambiarEstado(c, 'completada', 'Cita completada.');
  }

  cancelar(c: CitaAdmin): void {
    const ok = confirm(
      `¿Cancelar la cita de ${c.paciente_nombre} (${c.fecha}, ${this.hora(c)})?\n` +
      'Se eliminará de Google Calendar. El paciente no recibe un aviso automático.'
    );
    if (ok) this.cambiarEstado(c, 'cancelada', 'Cita cancelada.');
  }

  sincronizar(c: CitaAdmin): void {
    this.run(c, this.citasService.sincronizar(c.id), 'Cita sincronizada con Google Calendar.',
      r => ({ sincronizada_calendar: r.sincronizada_calendar }));
  }

  private cambiarEstado(c: CitaAdmin, estado: EstadoCita, mensaje: string): void {
    this.run(c, this.citasService.cambiarEstado(c.id, estado), mensaje, r => ({
      estado: r.estado,
      // Cancelling removes the event; if that failed the id is still there.
      sincronizada_calendar: r.estado === 'cancelada' ? !!r.google_event_id : c.sincronizada_calendar,
    }));
  }

  /** Run a request for one cita and patch it in place, keeping the scroll position. */
  private run<T>(c: CitaAdmin, req: Observable<T>, mensaje: string, cambios: (r: T) => Partial<CitaAdmin>): void {
    if (this.busy() !== null) return;
    this.busy.set(c.id);
    req.subscribe({
      next: r => {
        this.busy.set(null);
        this.citas.update(list => list.map(x => x.id === c.id ? { ...x, ...cambios(r) } : x));
        this.snack.open(mensaje, 'Cerrar', { duration: 3000 });
      },
      error: (err: HttpErrorResponse) => {
        this.busy.set(null);
        const expirada = err.status === 401;
        // The API explains 4xx/5xx in Spanish in `detail` (e.g. Calendar not configured).
        const detail: unknown = err.error?.detail;
        this.snack.open(
          expirada ? 'Sesión expirada. Inicia sesión de nuevo.'
            : typeof detail === 'string' ? detail : 'No se pudo actualizar la cita.',
          'Cerrar', { duration: 4000 }
        );
        if (expirada) this.auth.logout();
      },
    });
  }

  hora(c: CitaAdmin): string {
    return c.hora.slice(0, 5); // "HH:MM:SS" → "HH:MM"
  }

  estadoLabel(e: EstadoCita): string {
    return this.estados.find(o => o.value === e)?.label ?? e;
  }
}
