from dataclasses import replace
from datetime import timedelta
from threading import Event
import csv
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np
import xarray as xr

from geocode import GeoPoint
from gfs_core import GfsProfileError, GfsRun
from icing_io import IcingCancelled
from route_weather import route_geometry, corridor_mask, select_route_run, build_route_weather
from route_weather_config import normalize_route_map_params, initial_route_map_params, route_map_leads, RouteWeatherFrame
from route_weather_io import thunder_signal, pressure_level_ground_status, _check_field
from route_weather_export import export_route_weather_csv
from composite_map_meteorology import _field


class RouteWeatherTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b = GeoPoint(0,0,'A'), GeoPoint(0,2,'B')
        self.run=GfsRun('20261210','00')

    def test_input_limits_prevent_silent_coercion_and_invalid_times(self):
        for options in ({'wind':float('nan')},{'wind':15.001},{'from':1.5},{'step':0},
                        {'corridor':0},{'from':120,'to':124,'step':1},{'to':384,'step':1},
                        {'context':100},{'context':501},{'context':float('inf')},{'context':True}):
            with self.subTest(options=options), self.assertRaises(GfsProfileError):
                normalize_route_map_params(options)

    def test_weather_context_is_independent_from_route_corridor(self):
        a,b=GeoPoint(55.75,37.62,'Москва'),GeoPoint(54.2,37.6,'Тула')
        narrow=route_geometry(a,b,25,500)
        wide_corridor=route_geometry(a,b,100,500)
        self.assertEqual(narrow[3],wide_corridor[3])
        w,e,s,n=narrow[3]
        # The regional view includes approaching weather far outside a 50 km corridor.
        self.assertGreater((e-w)*111*np.cos(np.deg2rad(55)),1000)
        self.assertGreater((n-s)*110,1100)
        regional=route_geometry(a,b,50,750)[3]
        self.assertTrue(regional[0]<w and regional[1]>e and regional[2]<s and regional[3]>n)
        lat,lon=np.array([[55.0]]),np.array([[38.7]])
        self.assertFalse(corridor_mask(lat,lon,a,b,25)[0,0])
        self.assertTrue(corridor_mask(lat,lon,a,b,100)[0,0])

    def test_builder_passes_selected_context_to_regional_download(self):
        boxes=[]
        def loader(*args,**kwargs):
            boxes.append(args[2])
            return self._frame(*args,**kwargs)
        for context in (250,1000):
            data=build_route_weather(self.a,self.b,{'from':24,'mode':'single','context':context},self.run,
                frame_loader=loader,lead_checker=lambda *a:True)
            self.assertEqual(data.request['context'],context)
            self.assertEqual(data.bbox,boxes[-1])
        self.assertGreater(boxes[1][1]-boxes[1][0],boxes[0][1]-boxes[0][0])

    def test_route_window_crosses_hour_120_without_unpublished_hourly_leads(self):
        from gfs_core import canonical_leads
        canonical=set(canonical_leads())
        for start in canonical:
            with self.subTest(start=start):
                params=initial_route_map_params(start)
                leads=route_map_leads(params)
                self.assertEqual(leads[0],start)
                self.assertTrue(set(leads)<=canonical)
                self.assertLessEqual(len(leads),18)
                self.assertTrue(all(0<b-a<=3 for a,b in zip(leads,leads[1:])))
        self.assertEqual(route_map_leads(initial_route_map_params(119)),[119,120,123,126,129,132,135,138,141])

    def test_ground_status_preserves_unknown_surface_inputs(self):
        pressure=np.array([100000,np.nan,80000,np.nan,0,-1,100000])
        height=np.array([1000,1000,np.nan,-10,1000,1000,np.nan])
        expected=np.array([0,np.nan,1,1,np.nan,np.nan,np.nan])
        np.testing.assert_allclose(pressure_level_ground_status(850,pressure,height),expected,equal_nan=True)

    def test_corridor_exact_distance_has_round_ends(self):
        lat=np.array([[0,.4,.6,0,0]])
        lon=np.array([[1,1,1,-.2,-.6]])
        np.testing.assert_array_equal(corridor_mask(lat,lon,self.a,self.b,50),[[True,True,False,True,False]])
        rev=corridor_mask(lat,lon,self.b,self.a,50)
        np.testing.assert_array_equal(rev,corridor_mask(lat,lon,self.a,self.b,50))

    def test_geometry_covers_route_and_both_hemispheres(self):
        for a,b in ((GeoPoint(55.75,37.62,'A'),GeoPoint(54.2,37.6,'B')),
                    (GeoPoint(-33.87,151.2,'A'),GeoPoint(-35.28,149.13,'B'))):
            distance,lat,lon,(w,e,s,n)=route_geometry(a,b,50)
            self.assertTrue(5<distance<3000)
            self.assertTrue(np.all((lat>s)&(lat<n)&(lon>w)&(lon<e)))
            self.assertEqual((lat[0],lon[0]),(a.lat,a.lon))
        with self.assertRaises(GfsProfileError):
            route_geometry(GeoPoint(10,179,'A'),GeoPoint(10,-179,'B'),50)

    def test_one_run_must_publish_every_frame(self):
        old=GfsRun('20261209','18')
        selector=lambda lead,reference_time=None: self.run if reference_time is None else old
        checker=lambda date,cycle,lead: cycle=='18' or lead!=30
        selected=select_route_run([24,30,36],run_selector=selector,lead_checker=checker)
        self.assertEqual(selected,old)
        with self.assertRaises(GfsProfileError):
            select_route_run([24,30,36],self.run,lead_checker=checker)

    def test_cancel_stops_before_any_download(self):
        event=Event();event.set()
        with self.assertRaises(IcingCancelled):
            build_route_weather(self.a,self.b,run=self.run,cancel_event=event,
                                frame_loader=lambda *a,**k:self.fail('cancelled request downloaded'))

    def _frame(self,run,lead,bbox,params,**kwargs):
        lon,lat=np.meshgrid([.5,1,1.5],[.25,0,-.25])
        return RouteWeatherFrame(run,lead,run.run_datetime_utc+timedelta(hours=lead),lat,lon,
                                 {'cloud_pct':np.ones_like(lat)},np.ones_like(lat,dtype=bool))

    def test_grid_shift_and_other_run_are_rejected(self):
        for defect in ('grid','time'):
            def loader(*a,**kw):
                f=self._frame(*a,**kw)
                if a[1]==30:
                    if defect=='grid': f.lon=f.lon+.25
                    else:f.valid_time_utc+=timedelta(hours=1)
                return f
            with self.assertRaises(GfsProfileError):
                build_route_weather(self.a,self.b,{'to':30,'step':6},self.run,
                    frame_loader=loader,lead_checker=lambda *a:True)

    def test_every_lead_is_retained(self):
        data=build_route_weather(self.a,self.b,{'to':36,'step':6},self.run,
            frame_loader=self._frame,lead_checker=lambda *a:True)
        self.assertEqual([f.lead_hour for f in data.frames],[24,30,36])
        self.assertTrue(all(f.corridor_mask.all() for f in data.frames))

    def test_csv_preserves_native_grid_missing_values_and_wind_convention(self):
        data=build_route_weather(self.a,self.b,{'to':30,'step':6},self.run,
            frame_loader=self._frame,lead_checker=lambda *a:True)
        for frame in data.frames:
            frame.fields.update({key:np.full_like(frame.lat,value) for key,value in
                {'wind_speed_ms':5,'u10_ms':-5,'v10_ms':0,'gust_ms':16,
                 'precip_rate_mmh':np.nan,'thunder_signal':0}.items()})
            frame.fields['icing_index']=np.full_like(frame.lat,0.0001)
        data.frames[-1].fields['precip_rate_mmh'][:]=1e-8
        with tempfile.TemporaryDirectory() as tmp:
            path=export_route_weather_csv(data,Path(tmp)/'route.csv')
            with path.open(encoding='utf-8-sig') as stream:
                rows=list(csv.DictReader(stream))
        self.assertEqual(len(rows),len(data.route_lat)*2)
        first=rows[0]
        self.assertEqual(first['долгота_маршрута'],'0.0')
        self.assertEqual(first['долгота_узла_GFS'],'0.5')
        self.assertEqual(first['ветер_откуда_градусы'],'90.0')
        self.assertEqual(first['осадки_мгновенная_интенсивность_мм_ч'],'')
        self.assertEqual(first['условия_грозы'],'нет')
        self.assertEqual(first['земля_на_выбранном_уровне'],'не рассчитано')
        self.assertEqual(float(first['индекс_обледенения_0_100']),0.0001)
        self.assertEqual(float(rows[-1]['осадки_мгновенная_интенсивность_мм_ч']),1e-8)
        self.assertEqual({r['срок_ч'] for r in rows},{'24','30'})

    def test_thunder_unknown_cin_cannot_confirm_thunder(self):
        v=lambda x:np.array([[x]],float)
        args=[v(x) for x in (1500,np.nan,2,70,4,3)]
        signal,partial=thunder_signal(*args,1)
        self.assertTrue(np.isnan(signal[0,0]))
        args[1]=v(-20)
        self.assertEqual(thunder_signal(*args,1)[0][0,0],1)

    def test_thunder_known_or_branch_survives_partial_data(self):
        args=[np.array([[x]],float) for x in (1500,-20,np.nan,np.nan,4,1)]
        signal,partial=thunder_signal(*args,None)
        self.assertEqual(signal[0,0],1)
        self.assertTrue(partial[0,0])
        args[4][:]=np.nan
        self.assertTrue(np.isnan(thunder_signal(*args,None)[0][0,0]))

    def test_thunder_zero_is_proven_by_known_bound(self):
        args=[np.array([[x]],float) for x in (0,np.nan,np.nan,np.nan,np.nan,np.nan)]
        self.assertEqual(thunder_signal(*args,None)[0][0,0],0)
        args[0][:]=np.nan
        self.assertTrue(np.isnan(thunder_signal(*args,None)[0][0,0]))

    def test_instant_precipitation_selection_time_and_units(self):
        def field(step,value):
            a=xr.DataArray([[value]*2]*2,dims=('latitude','longitude'),
              coords={'latitude':[55,54.75],'longitude':[37,37.25],
                'time':np.datetime64('2026-12-10T00:00:00'), 'valid_time':np.datetime64('2026-12-11T00:00:00')},
              attrs={'GRIB_shortName':'prate','GRIB_typeOfLevel':'surface','GRIB_stepType':step,'units':'kg m**-2 s**-1'})
            return xr.Dataset({'prate':a})
        data=[field('avg',9),field('instant',.001)]
        item=_field(data,('prate',),type_of_level=('surface',),step_types=('instant',))
        checked=_check_field(item,self.run,24,('kg m**-2 s**-1',))
        np.testing.assert_array_equal(checked[0],np.full((2,2),.001))
        with self.assertRaises(GfsProfileError):_check_field(item,self.run,27,('kg m**-2 s**-1',))
        with self.assertRaises(GfsProfileError):_check_field(item,self.run,24,('m s**-1',))


if __name__=='__main__':unittest.main()
